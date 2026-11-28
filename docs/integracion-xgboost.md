# Integración operativa de XGBoost

Actualización del 28 de noviembre de 2026.

El Plan de compras usa XGBoost cuando dispone de al menos 56 días observados del insumo. Se incorporó a `main` el desarrollo de la rama `integrar-xgboost-plan`, con 90 árboles, profundidad máxima 4, tasa de aprendizaje 0,06 y semilla 42. La interfaz identifica el método utilizado. Con historial limitado se mantienen las referencias semanal y promedio; instalaciones antiguas sin XGBoost conservan Random Forest como respaldo.

La instalación normal y el archivo de dependencias verificadas incluyen XGBoost 3.4.1. Windows y Linux utilizan `xgboost-cpu`; macOS utiliza `xgboost`. Ambos proporcionan el módulo Python `xgboost`. Se evita instalar soporte de GPU en Render, que conserva su configuración gratuita. La documentación oficial de esta variante está en https://xgboost.readthedocs.io/en/stable/install.html.

La integración reutiliza el algoritmo y los hiperparámetros, pero se entrena por insumo con los datos operativos disponibles. No carga los pesos del modelo conjunto experimental: las variables y la preparación del historial operativo son distintas. Las pruebas de ausencia de información futura, aislamiento entre insumos y determinismo se ejecutan con XGBoost; existe además una prueba del respaldo con Random Forest.

## Relación con los resultados de la tesis

El estudio del 26 de noviembre se conserva sin modificar, incluidos su código de reproducción, datasets, métricas e informe. Encontró selección de XGBoost en las treinta réplicas, MAPE medio de 22,70 %, reducción de quiebres de 20,87 % y de demanda no atendida de 40,58 %. La cantidad vencida total bajó 2,13 %, sin diferencia concluyente, mientras que su costo aumentó 1,45 %.

Estos resultados pertenecen al experimento sintético y no son una evaluación nueva de la integración operativa. No permiten prometer esos porcentajes a un restaurante real. Para medir el cambio operativo se necesita una evaluación temporal propia con datos adecuados.

La calibración de los datos con referencias peruanas, el juicio de expertos y el SUS siguen pendientes de evidencia real. El software ya dispone de importación y cálculo de respuestas de expertos y usuarios en Investigación; esas respuestas no se generan automáticamente.
