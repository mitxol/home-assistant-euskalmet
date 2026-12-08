from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .api import (
    EuskalmetAPI,
    EuskalmetAPIError,
    EuskalmetAuthenticationError,
    EuskalmetConnectionError,
)
from .const import DOMAIN, MEASURES
from .forecast_location import (
    CONF_FORECAST_LOCATION,
    STATION_FORECAST,
    forecast_location_key,
)
from .geography import LocationDiscoveryError
from .pem import normalize_pem

EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))
PRIVATE_KEY_SELECTOR = TextSelector(TextSelectorConfig(multiline=True))


def _is_valid_private_key(pem: str) -> bool:
    """Comprobar que la clave se puede cargar como clave privada."""

    from cryptography.hazmat.primitives.serialization import (
        load_pem_private_key,
    )

    try:
        load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError):
        return False
    return True


def _clean_credentials(user_input: dict[str, Any]) -> dict[str, Any]:
    """Limpiar el correo y reconstruir la clave PEM pegada."""

    return {
        **user_input,
        "email": user_input["email"].strip(),
        "private_key": normalize_pem(user_input["private_key"]),
    }


EU_MEASURE_NAMES = {
    "temperature": "Tenperatura",
    "humidity": "Hezetasuna",
    "pressure": "Presioa",
    "wind_speed": "Haizearen abiadura",
    "wind_gust": "Haize-bolada handiena",
    "wind_direction": "Haizearen norabidea",
    "irradiance": "Eguzki-erradiazioa",
    "precipitation": "Prezipitazioa",
}


class EuskalmetConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configurar credenciales y una estación meteorológica elegida."""

    VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> EuskalmetOptionsFlow:
        """Permitir elegir otro municipio sin recrear la estación ni sus entidades."""
        return EuskalmetOptionsFlow()

    def __init__(self) -> None:
        """Inicializar el flujo de dos pasos."""

        self._credentials: dict[str, Any] = {}
        self._api: EuskalmetAPI | None = None
        self._stations: list[dict[str, Any]] = []
        self._selected_station: dict[str, Any] | None = None

    def _measure_names(self, keys: list[str]) -> str:
        """Mostrar nombres legibles de una lista de magnitudes."""

        use_eu = str(self.hass.config.language).lower().startswith("eu")
        return ", ".join(
            EU_MEASURE_NAMES[key] if use_eu else str(MEASURES[key]["name"])
            for key in keys
        )

    def _station_status(self, station: dict[str, Any]) -> str:
        """Resumir capacidades sin hacer excesivamente largo el selector."""

        available = station["available_measures"]
        missing = station["missing_measures"]
        count = f"{len(available)}/{len(MEASURES)}"
        use_eu = str(self.hass.config.language).lower().startswith("eu")

        if not missing:
            return f"{count} osoa" if use_eu else f"{count} completa"
        if len(available) <= 3:
            qualifier = "soilik" if use_eu else "solo"
            return f"{count} · {qualifier} {self._measure_names(available)}"
        qualifier = "gabe" if use_eu else "sin"
        return f"{count} · {qualifier} {self._measure_names(missing)}"

    async def _async_create_selected_entry(self) -> ConfigFlowResult:
        """Resolver los catálogos y crear la entrada seleccionada."""

        if self._api is None or self._selected_station is None:
            return await self.async_step_user()

        station = self._selected_station
        station_id = station["station_id"]
        detected = await self._api.discover_configuration_for_station(station_id)

        if any(
            entry.data.get("station_id") == station_id
            for entry in self._async_current_entries()
        ):
            return self.async_abort(reason="already_configured")

        await self.async_set_unique_id(station_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"Euskalmet - {station['station_name']}",
            data={
                **self._credentials,
                **detected,
                "latitude": station["station_latitude"],
                "longitude": station["station_longitude"],
                "available_measures": station["available_measures"],
            },
        )

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Validar las credenciales y preparar la lista de estaciones."""

        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _clean_credentials(user_input)
            if not await self.hass.async_add_executor_job(
                _is_valid_private_key, user_input["private_key"]
            ):
                errors["private_key"] = "invalid_private_key"

        if user_input is not None and not errors:
            api = EuskalmetAPI(
                session=async_get_clientsession(self.hass),
                email=user_input["email"],
                private_key=user_input["private_key"],
                time_zone=dt_util.get_default_time_zone(),
            )

            try:
                await api.get_regions()
                stations = await api.list_compatible_stations()
            except EuskalmetAuthenticationError:
                errors["base"] = "invalid_auth"
            except (EuskalmetConnectionError, EuskalmetAPIError):
                errors["base"] = "cannot_connect"
            except LocationDiscoveryError:
                errors["base"] = "cannot_load_stations"
            else:
                if not stations:
                    errors["base"] = "no_compatible_stations"
                else:
                    self._credentials = dict(user_input)
                    self._api = api
                    self._stations = stations
                    return await self.async_step_station()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("email"): EMAIL_SELECTOR,
                    vol.Required("private_key"): PRIVATE_KEY_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],
    ) -> ConfigFlowResult:
        """Iniciar la reautenticación cuando Euskalmet rechaza el JWT."""

        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Pedir de nuevo el correo y la clave privada."""

        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _clean_credentials(user_input)
            if not await self.hass.async_add_executor_job(
                _is_valid_private_key, user_input["private_key"]
            ):
                errors["private_key"] = "invalid_private_key"

        if user_input is not None and not errors:
            api = EuskalmetAPI(
                session=async_get_clientsession(self.hass),
                email=user_input["email"],
                private_key=user_input["private_key"],
                time_zone=dt_util.get_default_time_zone(),
            )
            try:
                await api.get_regions()
            except EuskalmetAuthenticationError:
                errors["base"] = "invalid_auth"
            except (EuskalmetConnectionError, EuskalmetAPIError):
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        "email": user_input["email"],
                        "private_key": user_input["private_key"],
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required("email"): EMAIL_SELECTOR,
                        vol.Required("private_key"): PRIVATE_KEY_SELECTOR,
                    }
                ),
                {"email": entry.data.get("email")},
            ),
            errors=errors,
        )

    async def async_step_station(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Elegir una estación compatible y crear una entrada independiente."""

        if self._api is None or not self._stations:
            return await self.async_step_user()

        errors: dict[str, str] = {}

        if user_input is not None:
            station_id = user_input["station_id"]
            station = next(
                (item for item in self._stations if item["station_id"] == station_id),
                None,
            )

            if station is None:
                errors["base"] = "station_not_available"
            else:
                self._selected_station = station

                if station["missing_measures"]:
                    return await self.async_step_confirm()

                try:
                    return await self._async_create_selected_entry()
                except EuskalmetAuthenticationError:
                    errors["base"] = "invalid_auth"
                except (EuskalmetConnectionError, EuskalmetAPIError):
                    errors["base"] = "cannot_connect"
                except (LocationDiscoveryError, TypeError, ValueError):
                    errors["base"] = "cannot_determine_location"

        options = [
            SelectOptionDict(
                value=station["station_id"],
                label=(
                    f"{station['station_name']} — "
                    f"{station['municipality']} — "
                    f"{self._station_status(station)}"
                ),
            )
            for station in self._stations
        ]

        return self.async_show_form(
            step_id="station",
            data_schema=vol.Schema(
                {
                    vol.Required("station_id"): SelectSelector(
                        SelectSelectorConfig(options=options)
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "station_count": str(len(options)),
            },
        )

    async def async_step_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirmar conscientemente una estación con datos incompletos."""

        if self._selected_station is None:
            return await self.async_step_station()

        errors: dict[str, str] = {}
        station = self._selected_station

        if user_input is not None:
            try:
                return await self._async_create_selected_entry()
            except EuskalmetAuthenticationError:
                errors["base"] = "invalid_auth"
            except (EuskalmetConnectionError, EuskalmetAPIError):
                errors["base"] = "cannot_connect"
            except (LocationDiscoveryError, TypeError, ValueError):
                errors["base"] = "cannot_determine_location"

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "station": station["station_name"],
                "available": self._measure_names(station["available_measures"]),
                "missing": self._measure_names(station["missing_measures"]),
            },
        )


class EuskalmetOptionsFlow(config_entries.OptionsFlowWithReload):
    """Configurar únicamente el municipio de previsión."""

    def __init__(self) -> None:
        self._locations: list[dict[str, str]] | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Elegir un municipio publicado en el catálogo oficial de Euskalmet."""
        errors: dict[str, str] = {}
        if self._locations is None:
            entry = self.config_entry
            api = EuskalmetAPI(
                session=async_get_clientsession(self.hass),
                email=entry.data["email"],
                private_key=entry.data["private_key"],
                time_zone=dt_util.get_default_time_zone(),
            )
            try:
                self._locations = await api.get_forecast_locations()
            except EuskalmetAuthenticationError:
                errors["base"] = "invalid_auth"
            except (EuskalmetConnectionError, EuskalmetAPIError):
                errors["base"] = "cannot_connect"
            else:
                if not self._locations:
                    self._locations = None
                    errors["base"] = "no_forecast_locations"

        if self._locations is None:
            # El botón Enviar permite reintentar sin cambiar la configuración.
            return self.async_show_form(
                step_id="init", data_schema=vol.Schema({}), errors=errors
            )

        allowed = {forecast_location_key(location) for location in self._locations}
        allowed.add(STATION_FORECAST)
        if user_input is not None and CONF_FORECAST_LOCATION in user_input:
            selected = user_input[CONF_FORECAST_LOCATION]
            if isinstance(selected, str) and selected in allowed:
                return self.async_create_entry(
                    title="",
                    data={
                        **self.config_entry.options,
                        CONF_FORECAST_LOCATION: selected,
                    },
                )
            errors[CONF_FORECAST_LOCATION] = "location_not_available"

        language = str(self.hass.config.language).lower()
        if language.startswith("eu"):
            automatic = "Estazioaren udalerria (automatikoa)"
        elif language.startswith("en"):
            automatic = "Station municipality (automatic)"
        else:
            automatic = "Municipio de la estación (automático)"
        options = [SelectOptionDict(value=STATION_FORECAST, label=automatic)]
        options.extend(
            SelectOptionDict(
                value=forecast_location_key(location),
                label=(
                    f"{location['location'].replace('-', ' ').title()} — "
                    f"{location['zone'].replace('_', ' ').title()}"
                ),
            )
            for location in sorted(
                self._locations, key=lambda location: location["location"]
            )
        )
        selected = self.config_entry.options.get(
            CONF_FORECAST_LOCATION, STATION_FORECAST
        )
        if not isinstance(selected, str) or selected not in allowed:
            selected = STATION_FORECAST
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_FORECAST_LOCATION): SelectSelector(
                            SelectSelectorConfig(options=options)
                        )
                    }
                ),
                {CONF_FORECAST_LOCATION: selected},
            ),
            errors=errors,
            description_placeholders={
                "station": self.config_entry.data.get("station_name", "")
            },
        )
