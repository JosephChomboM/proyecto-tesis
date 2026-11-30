"""The FastAPI interface: landing, guided demo, daily records, plan and menu over HTTP."""

import warnings

import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)
from fastapi.testclient import TestClient  # noqa: E402

from restaurante.service import RestaurantService, business_today  # noqa: E402
from restaurante.web.app import app  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RESTAURANTE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("RESTAURANTE_PUBLIC_DEMO", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    return TestClient(app)


def test_landing_sells_with_the_demo_week_and_never_touches_the_own_restaurant(client, tmp_path):
    page = client.get("/")
    assert page.status_code == 200
    assert "Compra lo justo para mañana." in page.text
    assert "La lista de esta semana de La Sazón de Carmen" in page.text
    assert "Total de la semana" in page.text
    assert not (tmp_path / "restaurant.sqlite3").exists()


def test_app_pages_require_choosing_a_workspace(client):
    response = client.get("/hoy", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"


def test_guided_demo_adds_a_dish_with_history_sells_it_and_shows_the_change(client, tmp_path):
    assert client.post("/espacio", data={"destino": "demo"}).url.path == "/recorrido"
    demo = RestaurantService(tmp_path / "demo.sqlite3")
    ids = demo.ingredients().set_index("name")["id"]
    page = client.post("/recorrido/plato", data={
        "nombre": "Ají de gallina", "precio": "17", "porciones": "20",
        f"insumo_{ids['Pollo']}": "0.18", f"insumo_{ids['Papa']}": "0.15"})
    assert "Ají de gallina ya tiene ventas" in page.text and "<svg" in page.text
    assert "Ají de gallina" in demo.dishes().name.tolist()
    page = client.post("/recorrido/venta", data={"porciones": "8", "token": "venta-1"})
    assert "Así cambió tu lista de la semana" in page.text
    assert "Pollo" in page.text and "+S/" in page.text
    page = client.post("/espacio", data={"destino": "propio"})
    assert page.url.path == "/carta"


def test_today_shows_sales_purchase_and_routine(client):
    client.post("/espacio", data={"destino": "demo"})
    page = client.get("/hoy")
    assert "Ventas de hoy" in page.text and "Tu día" in page.text
    assert ("Para comprar mañana" in page.text) or ("Próxima compra" in page.text)
    assert "Lo que vendiste en las últimas cuatro semanas" in page.text


def test_own_restaurant_from_menu_to_closed_day(client, tmp_path):
    client.post("/espacio", data={"destino": "propio"})
    service = RestaurantService(tmp_path / "restaurant.sqlite3")
    page = client.post("/carta/insumo", data={"nombre": "Arroz", "unidad": "kg", "costo": "4",
                                              "presentacion": "1", "vida": "20", "minimo": "1",
                                              "activo": "si"})
    assert "Insumo guardado" in page.text
    page = client.post("/carta/plato", data={"nombre": "Arroz de prueba", "precio": "12", "activo": "si"})
    assert page.url.path == "/carta" and "Lo que lleva una porción" in page.text
    ingredient = int(service.ingredients().iloc[0]["id"])
    dish = int(service.dishes().iloc[0]["id"])
    client.post("/carta/receta", data={"plato": dish, f"insumo_{ingredient}": "0.25"})
    page = client.post("/dia/compras", data={"insumo": ingredient, "modo": "presentacion", "cantidad": "2",
                                             "costo": "8", "token": "c1"})
    assert "Entró 2 kg de Arroz" in page.text
    page = client.post("/dia/ventas", data={f"plato_{dish}": "2", "token": "v1"})
    assert "Se guardaron 2 porciones" in page.text
    assert service.stock(business_today()).iloc[0]["available"] == pytest.approx(1.5)
    client.post("/dia/ventas", data={f"plato_{dish}": "2", "token": "v1"})  # double submit
    assert len(service.sales()) == 1
    page = client.post("/dia/cierre", data={"estado": "completo"})
    assert "Marca la casilla" in page.text and service.closures().empty
    page = client.post("/dia/cierre", data={"estado": "completo", "confirmo": "si"})
    assert "Día cerrado" in page.text and len(service.closures()) == 1
    assert client.get("/compras").status_code == 200
    csv = client.get("/compras.csv")
    assert csv.headers["content-type"].startswith("text/csv")


def test_inventory_search_and_errors_are_explained(client):
    client.post("/espacio", data={"destino": "demo"})
    page = client.get("/inventario", params={"q": "ARROZ"})
    stock = page.text.split('id="stock"')[1].split("</table>")[0]
    assert "Arroz" in stock and "Pollo" not in stock
    page = client.post("/dia/ventas", data={"token": "x"})
    assert "Anota al menos una porción vendida." in page.text


def test_public_demo_visitors_get_separate_databases(tmp_path, monkeypatch):
    monkeypatch.setenv("RESTAURANTE_PUBLIC_DEMO", "true")
    first, second = TestClient(app), TestClient(app)
    first.post("/espacio", data={"destino": "demo"})
    second.post("/espacio", data={"destino": "demo"})
    first.post("/dia/ventas", data={"plato_1": "1", "token": "p1"})
    assert first.cookies.get("mise") != second.cookies.get("mise")
    assert "Ya anotado este día: 25 porciones" in first.get("/dia").text
    assert "Ya anotado este día: 24 porciones" in second.get("/dia").text


def test_access_password_gates_the_app(client, monkeypatch):
    monkeypatch.setenv("RESTAURANTE_ACCESS_PASSWORD", "clave-larga-de-prueba-123")
    assert client.get("/", follow_redirects=False).headers["location"] == "/entrar"
    assert "La clave no es correcta." in client.post("/entrar", data={"clave": "mal"}).text
    assert "Compra lo justo" in client.post("/entrar", data={"clave": "clave-larga-de-prueba-123"}).text
