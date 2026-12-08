# Euskalmet 2.13.0

## Novedades

- **Estaciones colaborativas.** El asistente lista también las estaciones
  colaborativas (`KC`) del catálogo oficial, además de las automáticas
  completas (`KM`). La lista pasa de 54 a 78 estaciones; por ejemplo, ya
  aparece Gardea (Laudio/Llodio). Como con cualquier estación incompleta, se
  indican las magnitudes que faltan antes de crear la entrada y solo se crean
  los sensores disponibles. Gracias a @urtzai (#9, #10).
- **Municipio de previsión independiente de la estación.** Desde
  **Configurar** en la integración se puede elegir cualquier municipio del
  catálogo de Euskalmet para la previsión diaria y horaria, sin cambiar la
  estación ni sus entidades. Por ejemplo, observaciones de Miramón con
  previsión de Errenteria. Se puede volver en cualquier momento al municipio
  automático de la estación. Los avisos y el resto de sensores siguen ligados
  a la estación. Gracias a @alfre (#7, #8).
- La entidad meteorológica añade el atributo `estacion_medicion`.
- Traducción al inglés de la nueva pantalla de opciones.

## Actualización

- No requiere migración ni cambia los identificadores de las entidades
  existentes.
