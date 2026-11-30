"""Administrator workflows against an isolated local application."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from restaurante.service import RestaurantService, business_today

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("RESTAURANTE_DATA_DIR", str(tmp_path))
    return AppTest.from_file(str(APP), default_timeout=30)


def by_label(elements, label):
    return next(element for element in elements if element.label == label)


def navigate(app, page):
    by_label(app.radio, "Tu operación").set_value(page).run()
    assert not app.exception
    assert all(element.value != "None" for element in app.markdown)


def test_startup_requires_explicit_mode(app, tmp_path):
    app.run()
    assert not app.exception
    assert not (tmp_path / "restaurant.sqlite3").exists()  # The landing only reads the demo.
    by_label(app.button, "Comenzar mi restaurante").click().run()
    assert not app.exception
    assert (tmp_path / "restaurant.sqlite3").exists()
    assert RestaurantService(tmp_path / "restaurant.sqlite3").ingredients().empty
    navigate(app, "Lista de compras")
    assert any("Registra tus insumos" in message.value for message in app.info)


def test_demo_and_own_restaurant_are_isolated(app, tmp_path):
    app.run()
    by_label(app.button, "Ver el demo").click().run()
    assert not app.exception
    assert not RestaurantService(tmp_path / "demo.sqlite3").ingredients().empty
    by_label(app.selectbox, "Espacio de trabajo").select("Mi restaurante").run()
    assert not app.exception
    assert RestaurantService(tmp_path / "restaurant.sqlite3").ingredients().empty
    navigate(app, "Mi carta")
    assert not app.exception
    by_label(app.selectbox, "Espacio de trabajo").select("Demostración").run()
    assert not app.exception
    assert not RestaurantService(tmp_path / "demo.sqlite3").ingredients().empty


def test_purchase_sale_and_dashboard_persist(app, tmp_path):
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    ingredient = service.save_ingredient("Arroz", "kg", 4, 1, 20, 1)
    dish = service.save_dish("Arroz de prueba", 12)
    service.set_recipe(dish, {ingredient: 0.25})
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Registrar el día")
    by_label(app.number_input, "Cantidad recibida (kg)").set_value(5.0)
    by_label(app.button, "Registrar compra").click().run()
    assert not app.exception
    assert service.stock(business_today()).iloc[0]["available"] == pytest.approx(5)
    assert len(service.purchases()) == 1
    by_label(app.number_input, "Arroz de prueba").set_value(2)
    by_label(app.button, "Guardar ventas").click().run()
    assert not app.exception
    assert len(service.sales()) == 1
    assert service.stock(business_today()).iloc[0]["available"] == pytest.approx(4.5)
    navigate(app, "Hoy")
    assert by_label(app.metric, "Ventas de hoy").value == "S/ 24.00"
    navigate(app, "Lista de compras")
    assert not app.exception
    assert any("Método usado ahora:" in text.value for text in app.markdown)


def test_empty_history_forecast_renders_without_false_accuracy(app, tmp_path):
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    service.save_ingredient("Papa", "kg", 3, 5, 7, 2)
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Lista de compras")
    assert any("Aún no hay días cerrados" in text.value for text in app.markdown)
    assert not app.exception


def test_catalog_can_create_recipe_and_toggle_active(app, tmp_path):
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Mi carta")
    by_label(app.text_input, "Nombre del insumo").set_value("Pollo")
    by_label(app.number_input, "Costo de referencia por unidad (S/)").set_value(10.0)
    by_label(app.button, "Guardar insumo").click().run()
    assert not app.exception
    by_label(app.text_input, "Nombre del plato").set_value("Pollo al horno")
    by_label(app.number_input, "Precio de venta (S/)").set_value(18.0)
    by_label(app.button, "Guardar plato").click().run()
    assert not app.exception
    by_label(app.number_input, "Pollo (kg)").set_value(0.4)
    by_label(app.button, "Guardar receta").click().run()
    assert not app.exception
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    dish_id = int(service.dishes().iloc[0]["id"])
    assert service.recipe(dish_id).iloc[0]["quantity"] == pytest.approx(0.4)
    by_label(app.selectbox, "Plato a editar").select(dish_id).run()
    by_label(app.checkbox, "Plato activo").uncheck()
    by_label(app.button, "Guardar plato").click().run()
    assert not app.exception
    assert service.dishes().empty
    assert len(service.dishes(include_inactive=True)) == 1
    assert not service.recipe(dish_id).empty


def test_presentation_purchase_converts_quantity_and_unit_cost(app, tmp_path):
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    service.save_ingredient("Arroz", "kg", 4, 50, 90, 1)
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Registrar el día")
    by_label(app.radio, "Ingresar cantidad como").set_value("Presentaciones").run()
    by_label(app.number_input, "Número de presentaciones").set_value(2.0)
    by_label(app.number_input, "Costo por presentación (S/)").set_value(180.0)
    by_label(app.button, "Registrar compra").click().run()
    assert not app.exception
    assert service.purchases().quantity.iloc[0] == 100
    assert service.purchases().unit_cost.iloc[0] == 3.6
    assert service.purchases().total.iloc[0] == 360


def test_closure_requires_confirmation_and_enables_complete_history(app, tmp_path):
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    service.save_ingredient("Papa", "kg", 3, 5, 7, 0)
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Registrar el día")
    by_label(app.button, "Cerrar el día").click().run()
    assert service.closures().empty
    by_label(app.checkbox, "He revisado los registros y confirmo el cierre").check()
    by_label(app.button, "Cerrar el día").click().run()
    assert not app.exception
    assert len(service.closures()) == 1
    assert service.forecast_history().quantity.tolist() == [0]
    navigate(app, "Lista de compras")
    assert not app.exception


def test_demo_evaluation_renders_metrics(app):
    app.run()
    by_label(app.button, "Ver el demo").click().run()
    navigate(app, "Lista de compras")
    by_label(app.button, "Evaluar con historial disponible").click().run(timeout=60)
    assert not app.exception
    assert any("WAPE (%)" in frame.value.columns for frame in app.dataframe)


def test_today_shows_next_purchase_and_opens_daily_entry(app):
    app.run()
    by_label(app.button, "Ver el demo").click().run()
    navigate(app, "Hoy")
    assert any(header.value.startswith(("Para comprar mañana", "Próxima compra"))
               for header in app.subheader)
    assert by_label(app.metric, "Ventas de hoy").value != "S/ 0.00"
    by_label(app.button, "Registrar el día").click().run()
    assert not app.exception
    assert by_label(app.radio, "Tu operación").value == "Registrar el día"
    assert by_label(app.button, "Registrar compra")
    assert by_label(app.button, "Guardar ventas")


def test_landing_previews_the_demo_week_and_tour_adds_a_dish_with_sales(app, tmp_path):
    app.run()
    assert not app.exception
    assert any(header.value.startswith("La lista de esta semana") for header in app.subheader)
    by_label(app.button, "Ver el demo").click().run()
    assert by_label(app.radio, "Tu operación").value == "Recorrido"
    by_label(app.button, "Agregar a la carta").click().run(timeout=60)
    assert not app.exception and not app.error
    service = RestaurantService(tmp_path / "demo.sqlite3")
    assert "Ají de gallina" in service.dishes().name.tolist()
    assert any(header.value == "Ají de gallina ya tiene ventas" for header in app.subheader)
    by_label(app.button, "Registrar la venta").click().run(timeout=60)
    assert not app.exception and not app.error
    assert any(header.value == "Así cambió tu lista de la semana" for header in app.subheader)
    by_label(app.button, "Usarlo en mi restaurante").click().run()
    assert app.session_state["mode"] == "Mi restaurante"
    assert by_label(app.radio, "Tu operación").value == "Mi carta"


def test_inventory_search_filters_visible_table(app, tmp_path):
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    service.save_ingredient("Arroz", "kg", 4, 50, 90, 1)
    service.save_ingredient("Pollo", "kg", 12, 1, 2, 1)
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Inventario")
    by_label(app.text_input, "Buscar insumo").set_value("ARROZ").run()
    assert not app.exception
    stock_table = next(frame.value for frame in app.dataframe if "Disponible" in frame.value.columns)
    assert stock_table["Nombre"].tolist() == ["Arroz"]


def test_report_page_has_period_metrics_and_clear_empty_state(app):
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Reportes")
    assert by_label(app.metric, "Ventas registradas").value == "S/ 0.00"
    assert any("podrían estar incompletos" in message.value for message in app.warning)


def test_research_generates_separate_dataset_and_preserves_inventory(app, tmp_path):
    app.run()
    by_label(app.button, "Ver el demo").click().run()
    service = RestaurantService(tmp_path / "demo.sqlite3")
    before = service.lots().copy()
    navigate(app, "Estudio de la tesis")
    by_label(app.button, "Generar dataset sintético").click().run(timeout=60)
    assert not app.exception
    assert by_label(app.metric, "Días por serie").value == "731"
    assert any(button.label == "Descargar dataset y configuración (ZIP)" for button in app.get("download_button"))
    import pandas as pd
    pd.testing.assert_frame_equal(before, service.lots())


def test_public_research_does_not_offer_training(app, monkeypatch):
    monkeypatch.setenv("RESTAURANTE_PUBLIC_DEMO", "true")
    app.run()
    by_label(app.button, "Ver el demo").click().run()
    navigate(app, "Estudio de la tesis")
    assert not any(button.label == "Entrenar, evaluar y simular compras" for button in app.button)
    assert any("Render gratuito" in message.value for message in app.info)


def test_research_example_reports_open_without_training(app):
    app.run()
    by_label(app.button, "Ver el demo").click().run()
    navigate(app, "Estudio de la tesis")
    by_label(app.button, "Ver experimento de ejemplo").click().run()
    assert not app.exception
    assert not app.error
    assert by_label(app.metric, "Merma con pronóstico")


def test_plan_registers_exceptional_closure_and_explains_context(app, tmp_path):
    from datetime import timedelta
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    service.save_ingredient("Pollo", "kg", 10, 1, 2, 1)
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    navigate(app, "Lista de compras")
    by_label(app.selectbox, "Tipo de evento especial").select("closure")
    by_label(app.text_input, "Descripción del evento").set_value("Mantenimiento de cocina")
    by_label(app.button, "Guardar evento").click().run()
    assert not app.exception and not app.error
    assert service.events().iloc[0]["name"] == "Mantenimiento de cocina"
    plan = next(frame.value for frame in app.dataframe if "Contexto del día" in frame.value
                and "Demanda prevista" in frame.value)
    assert plan.iloc[0]["Contexto del día"] == "Mantenimiento de cocina"
    assert plan.iloc[0]["Demanda prevista"] == 0
    assert service.sales().empty and service.purchases().empty
    assert service.events().iloc[0].day == (business_today()+timedelta(days=1)).isoformat()
    by_label(app.button, "Retirar evento").click().run()
    assert not app.exception
    assert service.events().empty
    assert len(service.events(include_history=True)) == 2


def test_initial_setup_can_save_catalog_from_screen_with_preview(app, tmp_path):
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    assert by_label(app.radio, "Tu operación").value == "Mi carta"
    app.session_state["setup_grid_insumos"] = {
        "edited_rows": {0: {"insumo": "Pollo", "costo_unitario": 11.0}},
        "added_rows": [], "deleted_rows": []}
    app.run()
    by_label(app.button, "Revisar tabla inicial").click().run()
    assert not app.exception and not app.error
    service = RestaurantService(tmp_path/"restaurant.sqlite3")
    assert service.ingredients().empty  # Preview has no effects.
    by_label(app.button, "Guardar tabla inicial").click().run()
    assert not app.exception and not app.error
    assert service.ingredients().name.tolist() == ["Pollo"]
    assert len(service.imports()) == 1


def test_csv_preview_confirmation_and_reupload_in_ui(app, tmp_path):
    app.run()
    by_label(app.button, "Comenzar mi restaurante").click().run()
    content = b"Nombre,Unidad,Costo,Empaque,Vida util,Reserva\nPollo,kg,11,1,2,1\n"
    by_label(app.file_uploader, "Selecciona tu archivo CSV").set_value(("insumos.csv", content, "text/csv")).run()
    assert not app.exception and not app.error
    by_label(app.button, "Validar y previsualizar").click().run()
    service = RestaurantService(tmp_path/"restaurant.sqlite3")
    assert service.ingredients().empty
    by_label(app.button, "Confirmar importación").click().run()
    assert not app.exception and not app.error
    assert service.ingredients().name.tolist() == ["Pollo"]
    by_label(app.button, "Validar y previsualizar").click().run()
    by_label(app.button, "Confirmar importación").click().run()
    assert len(service.ingredients()) == 1 and len(service.imports()) == 1
