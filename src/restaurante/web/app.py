"""mise on the web: FastAPI routes, Jinja templates and htmx-boosted forms.

Run locally with:  python -m uvicorn restaurante.web.app:app --reload
"""

import os
import secrets
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

import pandas as pd
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from ..forecast import MODEL_NAME
from ..formatting import day_label, quantity, soles
from ..seed import DEMO_NAME, TOUR_DISH, add_demo_dish, demo_dish_sales
from ..service import DomainError, business_today
from . import workspace as ws
from .charts import daily_bars

HERE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    ws.sweep_public_demos()
    yield


app = FastAPI(title="mise", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("RESTAURANTE_SESSION_SECRET")
                   or secrets.token_hex(32), session_cookie="mise", same_site="lax",
                   https_only=os.environ.get("RENDER", "").lower() == "true", max_age=7 * 24 * 3600)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters.update(day=day_label, qty=quantity, soles=soles)
templates.env.globals.update(DEMO_NAME=DEMO_NAME, MODEL_NAME=MODEL_NAME)

NAV = [("hoy", "Hoy", "/hoy"), ("dia", "Registrar el día", "/dia"),
       ("compras", "Lista de compras", "/compras"), ("inventario", "Inventario", "/inventario"),
       ("carta", "Mi carta", "/carta")]
DAY_NAMES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
TABS = [("ventas", "Ventas"), ("compras", "Compras recibidas"), ("perdidas", "Pérdidas"),
        ("cierre", "Cerrar el día")]


# ---------------------------------------------------------------- helpers

def go(url, status=303):
    return RedirectResponse(url, status_code=status)


def flash(request, message, kind="ok"):
    request.session["flash"] = [kind, message]


def render(request, name, page=None, status=200, **context):
    session = request.session
    mode = session.get("mode")
    nav = ([("recorrido", "Recorrido", "/recorrido")] if mode == ws.DEMO else []) + NAV
    context.update(request=request, page=page, nav=nav, mode=mode, own_label=ws.own_label(),
                   public_demo=ws.is_public_demo(), today=business_today(),
                   tomorrow=business_today() + timedelta(days=1),
                   flash=session.pop("flash", None), token=uuid4().hex)
    return templates.TemplateResponse(request, name, context, status_code=status)


def workspace(request):
    """The visitor's service, or a redirect when they still need to choose or log in."""
    state = ws.access_state(request.session)
    if state != "open":
        return None, go("/entrar")
    if request.session.get("mode") not in (ws.DEMO, ws.OWN):
        return None, go("/")
    return ws.service_for(request.session, today=business_today()), None


def number(form, name, default=0.0):
    value = str(form.get(name, "")).strip().replace(",", ".")
    if not value:
        return default
    try:
        return float(value)
    except ValueError:
        raise DomainError(f"Revisa el número en «{name}».") from None


def parse_day(value, fallback):
    try:
        return date.fromisoformat(str(value)) if value else fallback
    except ValueError:
        return fallback


def on_day(frame, column, day):
    if frame.empty:
        return frame
    return frame[frame[column].astype(str).str[:10] == day.isoformat()]


def is_closed(service, day):
    closures = service.closures()
    return not closures.empty and day.isoformat() in closures["day"].astype(str).str[:10].tolist()


def rows(frame):
    return frame.to_dict("records")


# ---------------------------------------------------------------- landing and access

@app.get("/salud", response_class=PlainTextResponse)
@app.get("/_stcore/health", response_class=PlainTextResponse, include_in_schema=False)
def health():
    """/_stcore/health keeps the health check configured for the Streamlit service working."""
    return "ok"


@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    if ws.access_state(request.session) != "open":
        return go("/entrar")
    today = business_today()
    demo = ws.service_for(request.session, ws.DEMO, today)
    _, _, plan = ws.build_plan(demo, today)
    week = ws.weekly_by_ingredient(plan)
    week = week[week["suggested_quantity"] > 0].sort_values("estimated_cost", ascending=False)
    return render(request, "landing.html", week=rows(week.head(6)), week_more=max(0, len(week) - 6),
                  week_total=week["estimated_cost"].sum())


@app.get("/entrar", response_class=HTMLResponse)
def login_page(request: Request):
    state = ws.access_state(request.session)
    if state == "open":
        return go("/")
    return render(request, "login.html", disabled=state == "disabled")


@app.post("/entrar")
async def login(request: Request):
    form = await request.form()
    if ws.grant_access(request.session, str(form.get("clave", ""))):
        return go("/")
    flash(request, "La clave no es correcta.", "error")
    return go("/entrar")


@app.post("/espacio")
async def choose_workspace(request: Request):
    if ws.access_state(request.session) != "open":
        return go("/entrar")
    form = await request.form()
    mode = ws.DEMO if form.get("destino") == ws.DEMO else ws.OWN
    request.session.update(mode=mode)
    request.session.pop("tour", None)
    return go("/recorrido" if mode == ws.DEMO else "/carta")


@app.post("/demo/reiniciar")
def restart_demo(request: Request):
    if ws.access_state(request.session) != "open":
        return go("/entrar")
    ws.reset_demo(request.session)
    request.session.pop("tour", None)
    request.session["mode"] = ws.DEMO
    flash(request, "La demostración volvió a empezar.")
    return go("/recorrido")


@app.get("/respaldo")
def backup(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    filename = f"respaldo-{service.db_path.stem}-{business_today()}.sqlite3"
    return Response(service.backup(), media_type="application/vnd.sqlite3",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# ---------------------------------------------------------------- guided demo

@app.get("/recorrido", response_class=HTMLResponse)
def tour(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    if request.session["mode"] != ws.DEMO:
        return go("/hoy")
    today = business_today()
    state = request.session.get("tour", {})
    if state.get("dish_id") not in set(service.dishes()["id"].tolist()):
        state = {}
        request.session.pop("tour", None)
    step = 1 if not state else 3 if state.get("sold") else 2
    context = {"step": step, "state": state}
    if step == 1:
        name, price, portions, recipe = TOUR_DISH
        context.update(dish=dict(name=name, price=price, portions=portions),
                       ingredients=[dict(id=int(i.id), name=i.name, unit=i.unit,
                                         amount=recipe.get(i.name, 0.0))
                                    for i in service.ingredients().itertuples()])
    elif step == 2:
        history = demo_dish_sales(service)
        history = history[(history["dish"] == state["name"])
                          & (history["date"].dt.date > today - timedelta(days=28))]
        context["chart"], _ = daily_bars(history, single=state["name"], height=180)
        context["average"] = history["portions"].mean() if not history.empty else 0
    else:
        _, _, plan = ws.build_plan(service, today)
        before = pd.DataFrame(state["before"])
        change = ws.weekly_by_ingredient(plan).merge(
            before, on=["ingredient_id", "name", "unit"], how="left", suffixes=("", "_before")).fillna(0)
        change["more"] = change["suggested_quantity"] - change["suggested_quantity_before"]
        change["cost"] = change["estimated_cost"] - change["estimated_cost_before"]
        change = change[change["more"].abs() > 1e-9].sort_values("cost", ascending=False)
        now = service.stock(today).set_index("ingredient_id")["available"]
        context.update(change=rows(change), change_total=change["cost"].sum(),
                       stock=[dict(item, now=float(now.get(item["ingredient_id"], 0)))
                              for item in state.get("stock_before", [])])
    return render(request, "tour.html", page="recorrido", **context)


@app.post("/recorrido/plato")
async def tour_add(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    today = business_today()
    try:
        recipe = {int(i.id): number(form, f"insumo_{i.id}") for i in service.ingredients().itertuples()}
        recipe = {key: value for key, value in recipe.items() if value > 0}
        if not recipe:
            raise DomainError("Indica al menos un insumo de la receta.")
        _, _, before = ws.build_plan(service, today)
        name = str(form.get("nombre", "")).strip()
        dish_id = add_demo_dish(service, name, number(form, "precio"), recipe,
                                int(number(form, "porciones", 20)), today)
        request.session["tour"] = dict(
            dish_id=dish_id, name=name, recipe=list(recipe),
            before=[{k: (float(v) if k != "name" and k != "unit" else v) for k, v in row.items()}
                    for row in rows(ws.weekly_by_ingredient(before))])
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go("/recorrido")


@app.post("/recorrido/venta")
async def tour_sell(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    state = request.session.get("tour")
    if not state:
        return go("/recorrido")
    today = business_today()
    try:
        portions = int(number(form, "porciones", 8))
        stock = service.stock(today)
        stock = stock[stock["ingredient_id"].isin(state["recipe"])]
        service.record_sale({state["dish_id"]: portions}, today, str(form.get("token")))
        state.update(sold=portions, stock_before=[
            dict(ingredient_id=int(r.ingredient_id), name=r.name, unit=r.unit, available=float(r.available))
            for r in stock.itertuples()])
        request.session["tour"] = state
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go("/recorrido")


@app.post("/recorrido/otro")
def tour_again(request: Request):
    request.session.pop("tour", None)
    return go("/recorrido")


# ---------------------------------------------------------------- today

@app.get("/hoy", response_class=HTMLResponse)
def today_page(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    today = business_today()
    ingredients = service.ingredients()
    if ingredients.empty:
        return render(request, "hoy.html", page="hoy", empty=True)
    stock = service.stock(today)
    sales_today = on_day(service.sales(), "sold_on", today)
    critical = stock[stock["available"] <= stock["safety_stock"]]
    history, _, plan = ws.build_plan(service, today)
    planned = plan[plan["suggested_quantity"] > 0]
    next_day, next_rows = None, planned.iloc[0:0]
    if not planned.empty:
        next_day = date.fromisoformat(planned["date"].min())
        next_rows = planned[planned["date"] == next_day.isoformat()]
    lots = service.lots()
    near = lots.iloc[0:0]
    if not lots.empty:
        expires = pd.to_datetime(lots["expires_on"]).dt.date
        near = lots[(lots["remaining"] > 0) & (expires >= today) & (expires <= today + timedelta(days=2))]
    recent = demo_dish_sales(service)
    recent = recent[recent["date"].dt.date > today - timedelta(days=28)] if not recent.empty else recent
    chart, legend = daily_bars(recent)
    top = recent.groupby("dish")["portions"].sum().sort_values(ascending=False) if not recent.empty else None
    return render(
        request, "hoy.html", page="hoy", empty=False,
        sales_total=sales_today["total"].sum() if not sales_today.empty else 0,
        portions_today=int(sales_today["portions"].sum()) if not sales_today.empty else 0,
        stock_value=(stock["available"] * stock["cost"]).sum(), critical=rows(critical),
        has_history=not history.empty, next_day=next_day, next_rows=rows(next_rows),
        next_total=next_rows["estimated_cost"].sum(),
        purchases_today=len(on_day(service.purchases(), "received_on", today)),
        closed=is_closed(service, today),
        near=[dict(name=r.name, remaining=r.remaining, unit=r.unit,
                   expires=date.fromisoformat(str(r.expires_on)[:10])) for r in near.itertuples()],
        chart=chart, legend=legend, recent_total=int(top.sum()) if top is not None else 0,
        top_dish=top.index[0] if top is not None and len(top) else None)


# ---------------------------------------------------------------- the day's records

@app.get("/dia", response_class=HTMLResponse)
def day_page(request: Request, fecha: str = "", tab: str = "ventas"):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    today = business_today()
    day = min(parse_day(fecha, today), today)
    tab = tab if tab in dict(TABS) else "ventas"
    dishes = service.dishes()
    ingredients = service.ingredients()
    sales = on_day(service.sales(), "sold_on", day)
    purchases = on_day(service.purchases(), "received_on", day)
    waste = on_day(service.waste(), "occurred_on", day)
    selected = int(request.query_params.get("insumo") or (ingredients["id"].iloc[0] if not ingredients.empty else 0))
    current = ingredients[ingredients["id"] == selected]
    return render(
        request, "dia.html", page="dia", day=day, tab=tab, tabs=TABS,
        dishes=[dict(id=int(d.id), name=d.name, price=d.price, recipe=not service.recipe(d.id).empty)
                for d in dishes.itertuples()],
        ingredients=rows(ingredients), current=rows(current)[0] if not current.empty else None,
        all_ingredients=rows(service.ingredients(include_inactive=True)),
        sales_portions=int(sales["portions"].sum()) if not sales.empty else 0,
        sales_total=sales["total"].sum() if not sales.empty else 0,
        purchases=rows(purchases), waste=rows(waste), closed=is_closed(service, day))


def _back(day, tab):
    return f"/dia?fecha={day.isoformat()}&tab={tab}"


@app.post("/dia/ventas")
async def save_sales(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    day = parse_day(form.get("fecha"), business_today())
    try:
        items = {int(d.id): int(number(form, f"plato_{d.id}")) for d in service.dishes().itertuples()}
        items = {key: value for key, value in items.items() if value > 0}
        if not items:
            raise DomainError("Anota al menos una porción vendida.")
        service.record_sale(items, day, str(form.get("token")))
        flash(request, f"Se guardaron {sum(items.values())} porciones. El inventario ya descontó "
                       "lo que lleva cada receta.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go(_back(day, "ventas"))


@app.post("/dia/no-atendido")
async def save_unmet(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    day = parse_day(form.get("fecha"), business_today())
    try:
        service.record_unmet(int(number(form, "plato")), int(number(form, "porciones", 1)), day,
                             str(form.get("motivo", "")), str(form.get("token")))
        flash(request, "Pedido no atendido guardado.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go(_back(day, "ventas"))


@app.post("/dia/compras")
async def save_purchase(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    day = parse_day(form.get("fecha"), business_today())
    try:
        ingredient_id = int(number(form, "insumo"))
        ingredient = service.ingredients().set_index("id").loc[ingredient_id]
        amount, cost = number(form, "cantidad"), number(form, "costo")
        if form.get("modo") == "presentacion":
            amount *= float(ingredient["pack_size"])
            cost /= float(ingredient["pack_size"])
        expires = parse_day(form.get("vence"), day + timedelta(days=int(ingredient["shelf_life_days"]) - 1))
        service.receive_purchase(ingredient_id, amount, cost, day, expires, str(form.get("token")))
        flash(request, f"Entró {quantity(amount, ingredient['unit'])} de {ingredient['name']} al inventario.")
    except KeyError:
        flash(request, "Elige un insumo de la lista.", "error")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go(_back(day, "compras") + f"&insumo={form.get('insumo', '')}")


@app.post("/dia/perdidas")
async def save_waste(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    day = parse_day(form.get("fecha"), business_today())
    try:
        service.record_waste(int(number(form, "insumo")), number(form, "cantidad"),
                             str(form.get("motivo", "")), day, str(form.get("token")))
        flash(request, "Merma registrada. El inventario ya está actualizado.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go(_back(day, "perdidas"))


@app.post("/dia/cierre")
async def close_day(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    day = parse_day(form.get("fecha"), business_today())
    if form.get("confirmo") != "si":
        flash(request, "Marca la casilla para confirmar que revisaste el día.", "error")
        return go(_back(day, "cierre"))
    try:
        service.close_day(day, "closed" if form.get("estado") == "cerrado" else "complete")
        flash(request, "Día cerrado. La lista de compras ya usa estas ventas.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go(_back(day, "cierre"))


# ---------------------------------------------------------------- shopping list

def _plan_settings(params):
    def integer(name, default, low, high):
        try:
            return min(high, max(low, int(params.get(name, default))))
        except (TypeError, ValueError):
            return default
    try:
        safety = min(5.0, max(0.0, float(params.get("reserva", 1))))
    except ValueError:
        safety = 1.0
    days = [int(d) for d in params.getlist("atiende") if str(d).isdigit() and int(d) < 7] \
        if "atiende" in params else list(range(7))
    return dict(horizon=integer("dias", 7, 1, 7), lead=integer("plazo", 0, 0, 30), safety=safety,
                weekdays=tuple(days or range(7)))


@app.get("/compras", response_class=HTMLResponse)
def shopping(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    today = business_today()
    if service.ingredients().empty:
        return render(request, "compras.html", page="compras", empty=True)
    settings = _plan_settings(request.query_params)
    history, predictions, plan = ws.build_plan(service, today, **settings)
    planned = plan[plan["suggested_quantity"] > 0]
    notices = []
    if history.empty:
        notices.append("Aún no hay días cerrados: la lista solo repone tu stock mínimo. Anota tus ventas "
                       "y cierra el día para que el pronóstico aprenda.")
    elif not predictions.empty and predictions["missing_days"].max() > 0:
        notices.append("Hay días sin cerrar en tu historial; el pronóstico usa el último dato conocido.")
    if not is_closed(service, today):
        notices.append("Hoy sigue abierto, así que el stock aún puede cambiar. Revisa la lista otra vez "
                       "después de cerrar el día.")
    special = predictions[predictions.is_holiday | predictions.event_type.ne("")]
    if not special[special.is_open & (~special.context_used | special.comparable_days.lt(3))].empty:
        notices.append("Viene un feriado o evento con pocos antecedentes: revisa esas cantidades a mano.")
    days = []
    for day, group in planned.groupby("date", sort=True):
        order_on = date.fromisoformat(group["order_on"].iloc[0])
        context = group["context_label"].iloc[0]
        days.append(dict(day=date.fromisoformat(day), order_on=order_on, rows=rows(group),
                         total=group["estimated_cost"].sum(),
                         context=context if context and context != "Día habitual" else ""))
    methods = sorted(set(predictions["method"].astype(str))) if not predictions.empty else [MODEL_NAME]
    return render(
        request, "compras.html", page="compras", empty=False, days=days, notices=notices,
        late=not planned.empty and (planned["order_on"] < today.isoformat()).any(),
        plan_total=plan["estimated_cost"].sum(), count=int(planned["ingredient_id"].nunique()),
        next_order=date.fromisoformat(planned["order_on"].min()) if not planned.empty else None,
        settings=settings, day_names=list(enumerate(DAY_NAMES)), methods=", ".join(methods),
        query=str(request.url.query))


@app.get("/compras.csv")
def shopping_csv(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    _, _, plan = ws.build_plan(service, business_today(), **_plan_settings(request.query_params))
    planned = plan[plan["suggested_quantity"] > 0][
        ["order_on", "date", "name", "suggested_quantity", "unit", "estimated_cost", "context_label"]]
    planned.columns = ["Pedir a más tardar", "Fecha", "Insumo", "Compra sugerida", "Unidad",
                       "Costo estimado (S/)", "Contexto del día"]
    return Response(planned.to_csv(index=False).encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="lista_de_compras.csv"'})


# ---------------------------------------------------------------- inventory

@app.get("/inventario", response_class=HTMLResponse)
def inventory(request: Request, q: str = ""):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    today = business_today()
    stock = service.stock(today)
    visible = stock[stock["name"].str.contains(q, case=False, regex=False)] if q else stock
    lots = service.lots()
    lots = lots[lots["remaining"] > 0] if not lots.empty else lots
    return render(request, "inventario.html", page="inventario", q=q, stock=rows(visible),
                  total=len(stock), empty_count=int(stock.available.le(0).sum()) if not stock.empty else 0,
                  expired_count=int(stock.expired.gt(0).sum()) if not stock.empty else 0,
                  lots=rows(lots), ingredients=rows(service.ingredients(include_inactive=True)))


@app.post("/inventario/vencidos")
def expire(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    try:
        service.expire_stock(business_today())
        flash(request, "Lo vencido salió del inventario y quedó como merma.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go("/inventario")


@app.post("/inventario/conteo")
async def count(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    today = business_today()
    try:
        if form.get("confirmo") != "si":
            raise DomainError("Confirma que revisaste el conteo físico.")
        service.adjust_stock(int(number(form, "insumo")), number(form, "contado"), today,
                             str(form.get("motivo", "")), parse_day(form.get("vence"), today),
                             str(form.get("token")))
        flash(request, "Conteo registrado.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go("/inventario")


# ---------------------------------------------------------------- menu

@app.get("/carta", response_class=HTMLResponse)
def menu(request: Request, tab: str = "insumos", id: int | None = None):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    tab = tab if tab in ("insumos", "platos", "recetas") else "insumos"
    ingredients = service.ingredients(include_inactive=True)
    dishes = service.dishes(include_inactive=True)
    editing = None
    if tab == "insumos" and id is not None and id in set(ingredients["id"]):
        editing = rows(ingredients[ingredients["id"] == id])[0]
    if tab == "platos" and id is not None and id in set(dishes["id"]):
        editing = rows(dishes[dishes["id"] == id])[0]
    recipe_dish = None
    recipe = {}
    if tab == "recetas" and not dishes.empty:
        recipe_dish = id if id in set(dishes["id"]) else int(dishes["id"].iloc[0])
        recipe = dict(zip(*service.recipe(recipe_dish).values.T, strict=True))
    return render(request, "carta.html", page="carta", tab=tab, ingredients=rows(ingredients),
                  dishes=[dict(d, has_recipe=not service.recipe(d["id"]).empty) for d in rows(dishes)],
                  editing=editing, recipe_dish=recipe_dish,
                  recipe={int(k): float(v) for k, v in recipe.items()},
                  units=["kg", "g", "L", "ml", "unidad"])


@app.post("/carta/insumo")
async def save_ingredient(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    existing = int(form["id"]) if form.get("id") else None
    try:
        item = service.save_ingredient(
            str(form.get("nombre", "")), str(form.get("unidad", "kg")), number(form, "costo"),
            number(form, "presentacion", 1), int(number(form, "vida", 3)), number(form, "minimo"),
            ingredient_id=existing)
        service.set_ingredient_active(item, form.get("activo") == "si")
        flash(request, "Insumo guardado.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
        return go(f"/carta?tab=insumos{'&id=' + str(existing) if existing else ''}")
    return go("/carta?tab=insumos")


@app.post("/carta/plato")
async def save_dish(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    existing = int(form["id"]) if form.get("id") else None
    try:
        dish_id = service.save_dish(str(form.get("nombre", "")), number(form, "precio"), dish_id=existing)
        service.set_dish_active(dish_id, form.get("activo") == "si")
        flash(request, "Plato guardado. Ahora define su receta.")
        return go(f"/carta?tab=recetas&id={dish_id}")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
        return go(f"/carta?tab=platos{'&id=' + str(existing) if existing else ''}")


@app.post("/carta/receta")
async def save_recipe(request: Request):
    service, redirect = workspace(request)
    if redirect:
        return redirect
    form = await request.form()
    dish_id = int(number(form, "plato"))
    try:
        items = {int(i.id): number(form, f"insumo_{i.id}")
                 for i in service.ingredients(include_inactive=True).itertuples()}
        service.set_recipe(dish_id, {key: value for key, value in items.items() if value > 0})
        flash(request, "Receta guardada. Las ventas anteriores conservan su consumo original.")
    except (DomainError, ValueError) as error:
        flash(request, str(error), "error")
    return go(f"/carta?tab=recetas&id={dish_id}")
