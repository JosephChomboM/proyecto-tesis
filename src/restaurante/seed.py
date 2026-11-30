"""Explicit synthetic demonstration setup; never called for an own restaurant."""

import hashlib
from datetime import timedelta

import numpy as np
import pandas as pd

from .db import transaction
from .service import DomainError, business_today

DEMO_NAME = "La Sazón de Carmen"
HISTORY_DAYS = 90
WEEKEND_FACTOR = 1.20

INGREDIENTS = [
    ("Pollo", "kg", 10.5, 1.0, 3, 2.0, 18.0),
    ("Arroz", "kg", 4.2, 5.0, 90, 3.0, 30.0),
    ("Papa", "kg", 3.0, 5.0, 14, 3.0, 25.0),
    ("Cebolla", "kg", 3.2, 1.0, 14, 1.0, 8.0),
    ("Tomate", "kg", 4.5, 1.0, 5, 1.0, 5.0),
    ("Aceite", "L", 8.0, 1.0, 120, 1.0, 8.0),
    ("Carne de res", "kg", 28.0, 1.0, 3, 1.5, 8.0),
    ("Ají amarillo", "kg", 9.0, 1.0, 7, 0.5, 3.0),
]
DISHES = [
    ("Arroz con pollo", 16.0, {1: 0.22, 2: 0.15, 4: 0.04, 6: 0.02}, 25),
    ("Lomo saltado", 24.0, {7: 0.20, 2: 0.13, 3: 0.20, 4: 0.06, 5: 0.06, 6: 0.03, 8: 0.01}, 15),
    ("Pollo a la plancha", 19.0, {1: 0.25, 3: 0.20, 5: 0.06, 6: 0.02}, 18),
]
# Lunch so far: the demo opens on a day that is already moving.
TODAY_SO_FAR = {"Arroz con pollo": 11, "Lomo saltado": 6, "Pollo a la plancha": 7}
# The dish the guided tour proposes to add, with its recipe by ingredient name.
TOUR_DISH = ("Ají de gallina", 17.0, 20,
             {"Pollo": 0.18, "Arroz": 0.12, "Papa": 0.15, "Ají amarillo": 0.04, "Cebolla": 0.03,
              "Aceite": 0.02})


def _ensure_demo(service):
    if service.db_path.name == "restaurant.sqlite3":
        raise DomainError("Los datos de demostración no se cargan en el restaurante propio.")


def _history(connection, today, dish_id, recipe, base, rng):
    """Daily portions for one dish, and the ingredient demand they imply."""
    for offset in range(HISTORY_DAYS, 0, -1):
        day = (today - timedelta(days=offset)).isoformat()
        factor = WEEKEND_FACTOR if (today - timedelta(days=offset)).weekday() >= 5 else 1.0
        portions = max(0, int(rng.normal(base * factor, base * 0.12)))
        connection.execute("INSERT INTO demo_dish_sales VALUES (?,?,?)", (day, dish_id, portions))
        for ingredient, quantity in recipe.items():
            connection.execute(
                "INSERT INTO demo_demand VALUES (?,?,?) ON CONFLICT(date, ingredient_id) "
                "DO UPDATE SET quantity=quantity+excluded.quantity", (day, ingredient, portions * quantity))


def seed_demo(service, today=None):
    """Seed once, atomically. Existing demo changes survive every restart."""
    today = today or business_today()
    _ensure_demo(service)
    with transaction(service.db_path) as connection:
        if connection.execute("SELECT value FROM metadata WHERE key='demo_seeded'").fetchone():
            return
        if connection.execute("SELECT 1 FROM ingredients LIMIT 1").fetchone():
            raise DomainError("La demostración necesita una base vacía; no se reemplazaron tus datos.")
        for name, unit, cost, pack, life, safety, stock in INGREDIENTS:
            ingredient_id = connection.execute(
                "INSERT INTO ingredients(name,unit,cost,pack_size,shelf_life_days,safety_stock) "
                "VALUES (?,?,?,?,?,?)", (name, unit, cost, pack, life, safety)).lastrowid
            connection.execute(
                "INSERT INTO purchases(ingredient_id,quantity,remaining,unit_cost,received_on,expires_on)"
                " VALUES (?,?,?,?,?,?)", (ingredient_id, stock, stock, cost, today.isoformat(),
                                         (today + timedelta(days=life - 1)).isoformat()))
        rng = np.random.default_rng(42)
        for name, price, recipe, base in DISHES:
            dish_id = connection.execute("INSERT INTO dishes(name,price) VALUES (?,?)",
                                         (name, price)).lastrowid
            connection.executemany("INSERT INTO recipes VALUES (?,?,?)",
                                   [(dish_id, ingredient, qty) for ingredient, qty in recipe.items()])
            _history(connection, today, dish_id, recipe, base, rng)
        connection.execute("INSERT INTO metadata VALUES ('demo_seeded',?)", (today.isoformat(),))
        connection.execute("INSERT INTO metadata VALUES ('data_source','synthetic_demo_unvalidated')")
        dishes = service.dishes()
        items = {int(dishes.loc[dishes.name == name, "id"].iloc[0]): portions
                 for name, portions in TODAY_SO_FAR.items()}
        service.record_sale(items, today, f"demo-lunch-{today.isoformat()}")


def add_demo_dish(service, name, price, recipe, daily_portions, today=None):
    """Add a dish to the demo with three months of simulated sales behind it.

    recipe maps ingredient ids to quantities per portion. Only the demo database accepts it.
    """
    today = today or business_today()
    _ensure_demo(service)
    if not 1 <= int(daily_portions) <= 500:
        raise DomainError("Indica entre 1 y 500 porciones al día.")
    with transaction(service.db_path) as connection:
        dish_id = service.save_dish(name, price)
        service.set_recipe(dish_id, recipe)
        seed = int(hashlib.sha256(name.strip().lower().encode()).hexdigest()[:8], 16)
        _history(connection, today, dish_id, service.recipe(dish_id).set_index("ingredient_id")["quantity"]
                 .to_dict(), int(daily_portions), np.random.default_rng(seed))
    return dish_id


def demo_dish_sales(service):
    """Simulated daily portions per dish, plus anything sold for real in the demo."""
    return service._frame(
        "SELECT s.date,d.name dish,s.portions FROM demo_dish_sales s JOIN dishes d ON d.id=s.dish_id "
        "UNION ALL SELECT substr(v.sold_on,1,10) date,l.dish_name dish,SUM(l.portions) portions "
        "FROM sales v JOIN sale_lines l ON l.sale_id=v.id GROUP BY substr(v.sold_on,1,10),l.dish_name "
        "ORDER BY date").assign(date=lambda frame: pd.to_datetime(frame["date"]))
