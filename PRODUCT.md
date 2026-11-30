# mise — producto

## Quién lo usa
El dueño o administrador de un restaurante MYPE de Lima (menú criollo, cevichería, pollería).
Decide las compras por experiencia o por el promedio de las últimas semanas, lleva sus ventas
en un cuaderno o una hoja de cálculo y no tiene tiempo ni formación técnica para leer métricas.
Usa la app en el local, de día, en una laptop o en el celular, antes o después del servicio.

## Qué tiene que resolver
Una pregunta diaria: **¿cuánto compro de cada insumo para mañana y cuándo lo pido?**
Para responderla, la app necesita tres cosas del dueño, en este orden: su carta (insumos,
platos y recetas), lo que pasa cada día (ventas, compras recibidas, pérdidas) y el cierre del día.

## La investigación detrás
Tesis USIL 2026 (Chombo Morocho y Cáceres Murga): modelo de Machine Learning para predecir la
demanda diaria de insumos. En 30 simulaciones de dos años, XGBoost fue el modelo elegido en todas;
comprar según su pronóstico redujo los días con quiebre de stock en 20,87 % y la demanda no atendida
en 40,58 %. La merma bajó solo 2,13 %, sin significancia. El MAPE medio fue 22,70 % (meta: 20 %).
Son datos sintéticos de un generador aún no calibrado; falta validar con expertos y usuarios (SUS).
La app debe decir esto con honestidad: ayuda a que no falte lo que más se vende; no promete menos merma.

## Tono
Español de Lima, directo, de tú. Habla de insumos, platos, porciones, pedidos y soles; no de
modelos, WAPE o réplicas, salvo en el módulo del estudio. Sin adornos ni frases de marketing.

## Superficies
- Operativa (modo Operate): Hoy · Registrar el día · Lista de compras · Inventario · Mi carta · Reportes.
- Estudio de la tesis (modo Operate/Read): generación de datos, experimentos, resultados, Aiken y SUS.
