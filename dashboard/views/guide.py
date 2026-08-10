"""Página Guía: cómo leer el dashboard sin saber estadística ni apuestas.

Texto plano y sin jerga. Cada gráfico tiene además un desplegable
':material/help: Cómo leer este gráfico' junto a él con la versión corta.
"""

import streamlit as st

GUIDE = """
## La idea del proyecto, en una frase

Pinnacle es la casa de apuestas que mejor pone los precios; las casas "soft"
(williamhill, betvictor, winamax, marathonbet) tardan más en reaccionar.
Queremos comprobar con datos si esos retrasos dejan precios "demasiado buenos"
que se puedan aprovechar.

## Los cuatro conceptos que hacen falta

**Cuota**: lo que paga una apuesta. Cuota 2.00 = si aciertas, doblas.
Cuanto más alta la cuota para el mismo resultado, mejor para ti.

**Cierre de Pinnacle**: el último precio de Pinnacle justo antes de empezar el
partido. Es la mejor estimación disponible del precio "correcto", porque a esa
hora Pinnacle ya ha absorbido todo el dinero informado. Lo usamos como vara de
medir. Solo nos fiamos del cierre si lo capturamos en los **últimos 15
minutos** antes del partido ("benchmark válido").

**CLV** (Closing Line Value): compara el precio que capturamos en una casa
soft con el cierre de Pinnacle, en porcentaje.
- CLV **+2%** = el precio soft era un 2% mejor que el cierre. Bien.
- CLV **−5%** = era un 5% peor. Lo normal (las casas cobran margen).
- Batir al cierre de forma **consistente** es la señal aceptada de que una
  estrategia de apuestas tiene ventaja real, aunque a corto plazo se pierda.

**Muestra**: cuántos CLV hemos podido medir. Con pocos datos cualquier
resultado puede ser casualidad; la meta mínima del POC es **100**.

## Lo más importante: un precio visto no es una apuesta hecha

Cada vez que consultamos precios guardamos una foto (un **snapshot**). Eso es una
**observación**. Una **apuesta** es otra cosa: es una **decisión** de poner dinero en
ese precio concreto en ese momento concreto.

Si promedias el CLV de todas las fotos, estás promediando a la vez el local, el
empate y el visitante de todos los partidos. Eso equivale a apostar a los tres
resultados en cada partido, y ahí siempre pierdes el margen que cobra la casa. Por eso
el promedio global sale alrededor de **−7%**: ese número **no dice si hay ventaja**,
dice **cuánto cobra la casa** (se llama *vig* o margen).

Para saber si hay ventaja hace falta una **regla**: "apuesto solo cuando la cuota de la
casa soft está al menos un 2% por encima de lo que dice Pinnacle **en ese mismo
instante**". Entonces se mira el CLV **solo de las apuestas que la regla eligió**.

Dos condiciones para que eso valga algo:

1. La regla decide con lo que se veía **en ese momento**. Nunca puede mirar el cierre:
   el cierre todavía no existe cuando apuestas. Elegir a posteriori las capturas que ya
   sabemos que salieron bien no demuestra nada — con suficientes fotos siempre hay
   alguna buena por pura casualidad.
2. La regla se fija **antes** de mirar el resultado (está escrita en `config.yaml` con
   fecha). Si se toca el umbral hasta que el número salga bonito, lo que se ha
   encontrado es el umbral, no la ventaja.

## Página "Go / No-Go"

Responde a LA pregunta del proyecto: ¿hay ventaja o no?

- **Titular**: el CLV medio de las apuestas que dispara la regla, con su margen de
  error y tres recuentos que no son lo mismo: *snapshots evaluados* (fotos miradas),
  *apuestas* (decisiones tomadas) y *eventos* (partidos distintos). El que manda es el
  de **eventos**: varias apuestas del mismo partido se mueven juntas, así que cuentan
  casi como una sola. 500 apuestas repartidas en 3 partidos son 3 pruebas, no 500.
- **Veredicto**, tres posibles:
  - *Edge detectable a esta cadencia* — el margen de error queda entero por encima de 0.
  - *Inconcluso* — el margen cruza el 0, o hay pocos partidos. Falta capturar más.
  - *No capturable a esta cadencia* — queda entero por debajo de 0. Ojo al matiz: **no
    significa "no existe ventaja"**. Consultamos precios cada 3 horas; una ventana que
    se abre y se cierra en 20 minutos no la vemos. Lo honesto es decir que con este
    ritmo de captura no se puede aprovechar, no que no exista.
- **Margen medio vs cierre (vig)**: el promedio de todas las fotos. Está abajo, como
  contexto, porque es la línea base que la regla tiene que batir — no un resultado.
- **CLV medio por soft book**: el veredicto por casa. Barras por debajo de 0 =
  sus precios son peores que el cierre = sin ventaja. La rayita negra es el
  margen de error; mientras cruce el 0, el veredicto de esa casa no es firme.
- **Distribución de CLV**: en vez del promedio, la forma completa de los datos —
  dónde está el grueso de los casos y hasta dónde llegan los extremos. Sirve para
  ver si dentro de un promedio malo se esconde una minoría de capturas buenas (la
  "cola" a la derecha del 0).
- **CLV por horizonte al kickoff**: ¿los precios buenos aparecen 24h antes del
  partido, o en la última hora? Si alguna franja horaria vive por encima de 0,
  esa es la ventana donde apostar.
- **CLV por deporte**: lo mismo separado por competición, porque fútbol (3
  resultados posibles) y béisbol (2) no se calculan igual y mezclarlos engaña.
- **Crecimiento de la muestra**: cuánta evidencia acumulamos por día y cuánto
  falta para la meta de 100.

## Página "Backtest"

El taller donde se toquetea la regla: mover el umbral, cambiar cómo se cuentan las
apuestas repetidas, y ver cuánto cambia el resultado.

- **Las apuestas, una a una**: la lista completa de lo que la regla habría apostado, con
  la comparación que la disparó (cuota de la casa soft frente a la de Pinnacle en ese
  mismo momento) y lo que pasó después. Es la forma de comprobar a mano si cada decisión
  tenía sentido, en vez de fiarse del promedio. La columna *estado* dice por qué algunas
  no cuentan: **pendiente** = el partido aún no se ha jugado, se espera; **sin cierre
  válido** = el último precio de Pinnacle se capturó demasiado pronto para servir de vara
  de medir, y eso sí es un fallo de captura que cuesta observaciones.
- **Sensibilidad al umbral**: cada punto es una regla más exigente. Mira siempre las
  barras (cuántas apuestas quedan) junto a la línea: exigir más casi siempre "mejora"
  el promedio, pero lo hace quedándose con cuatro apuestas, y cuatro apuestas no
  demuestran nada.
- **Sensibilidad al dedup**: si la misma oportunidad sigue ahí tres consultas seguidas,
  ¿es una apuesta o son tres? Por defecto cuenta **una**. Si el resultado solo aguanta
  contándolas todas, lo que se está midiendo es el mismo movimiento repetido.
- **Por soft book**: *marathonbet* está marcada como **control**. Opera casi como una
  casa sharp, así que lo esperable es que la regla dispare poco sobre ella. Si saliera
  tan "rentable" como las demás, sospecharíamos de un fallo del cálculo antes que de
  una ventaja real.

Nada de lo que se mueva aquí cambia el veredicto: el veredicto es el de la regla fijada
de antemano, y está en Go / No-Go.

## Página "Trayectorias"

Zoom a un partido concreto. Elige evento y resultado (outcome) y verás:

- **Cuota soft vs cierre Pinnacle**: cómo fue moviéndose el precio de cada
  casa a medida que se acercaba el partido (el tiempo avanza hacia la
  derecha). La línea discontinua es el cierre de Pinnacle: los momentos en que
  una casa está POR ENCIMA son los precios que buscamos.
- **CLV a lo largo del tiempo**: la misma película traducida a "% mejor o peor
  que el cierre".

El filtro "Con CLV válido" enseña solo partidos ya cerrados con benchmark
fiable; "Todos" incluye los futuros (su línea de cierre aún puede moverse).

## Página "Operaciones"

Salud del sistema de captura — si esto falla, los análisis cojean.

- **Salud de capturas (mapa de calor)**: un cuadrado por día y deporte. Oscuro
  = día completo (8 capturas), claro = incompleto, vacío = día sin capturar.
- **Crecimiento de capturas**: total de precios guardados por día; debe subir
  siempre. Un tramo plano = día perdido.
- **Gaps detectados**: los huecos concretos, con fecha y duración.
- **Próximas capturas programadas**: lo que el sistema planea capturar y
  cuándo (consultarlo no gasta créditos de la API).
- **Tablas de datos**: los CLV calculados y las cuotas crudas tal cual se
  capturaron, con filtros. Para auditar cualquier número que veas en los
  gráficos.

## Cómo leer el margen de error (la rayita negra)

Aparece en varios gráficos y es lo más importante para no engañarse: es el
rango donde casi seguro (95%) está el valor real. Regla práctica:

- Rayita **entera por encima de 0** → ventaja real detectada.
- Rayita **entera por debajo de 0** → confirmado que no hay ventaja ahí.
- Rayita **cruzando el 0** → aún no se sabe; hacen falta más datos.
"""


def render() -> None:
    st.title("Guía: cómo leer este dashboard")
    st.caption(
        "Para leerla junto a los gráficos: cada uno tiene también un desplegable "
        "':material/help: Cómo leer este gráfico' con la versión corta."
    )
    st.markdown(GUIDE)
