"""The selling surfaces: the landing page and the guided demo tour.

Everything shown here comes from the demo restaurant's real records and the same plan
the owner would use. Figures from the thesis are quoted with their limits.
"""

from datetime import timedelta
from html import escape

import pandas as pd
import streamlit as st

from .presentation import item_list, page_header, quantity, sales_chart, soles
from .seed import DEMO_NAME, TOUR_DISH, add_demo_dish, demo_dish_sales
from .service import DomainError

TOUR_STEPS = ["Agrega un plato", "Véndelo", "Mira tu compra"]


def _stepper(current):
    items = "".join(
        f'<li class="{"is-done" if index < current else "is-current" if index == current else ""}"'
        f'{" aria-current=step" if index == current else ""}><span>{index}</span>{escape(label)}</li>'
        for index, label in enumerate(TOUR_STEPS, start=1))
    st.markdown(f'<ol class="mise-steps">{items}</ol>', unsafe_allow_html=True)


def _weekly_by_ingredient(plan):
    return plan.groupby(["ingredient_id", "name", "unit"], as_index=False)[
        ["suggested_quantity", "estimated_cost"]].sum()


def _total(label, value):
    st.markdown(f'<div class="mise-total"><span>{escape(label)}</span><span>{escape(value)}</span></div>',
                unsafe_allow_html=True)


def week_by_ingredient(plan):
    return _weekly_by_ingredient(plan)


def tour_page(service, today, build_plan, switch_workspace):
    state = st.session_state.setdefault("tour", {})
    dishes = service.dishes()
    if state.get("dish_id") not in set(dishes["id"].tolist()):
        state.clear()
    step = 1 if "dish_id" not in state else 3 if state.get("sold") else 2
    page_header("Pruébalo en tres pasos",
                f"Estás en {DEMO_NAME}, un menú criollo de ejemplo con tres meses de ventas. "
                "Agrega un plato nuevo, véndelo y mira cómo cambia lo que tienes que comprar.")
    _stepper(step)
    [_add_dish, _sell_dish, _show_change][step - 1](service, today, build_plan, state, switch_workspace)


def _add_dish(service, today, build_plan, state, switch_workspace):
    ingredients = service.ingredients()
    name, price, portions, recipe = TOUR_DISH
    st.subheader("Agrega un plato a la carta")
    st.write(f"Imagina que desde mañana vendes {name.lower()}. Escribe cuánto lleva cada porción: "
             "mise le pone tres meses de ventas de ejemplo para que veas el efecto en tus compras.")
    with st.form("tour_dish"):
        a, b, c = st.columns([2, 1, 1])
        dish_name = a.text_input("Plato nuevo", value=name)
        dish_price = b.number_input("Precio (S/)", min_value=0.0, value=price, step=1.0)
        daily = c.number_input("Porciones al día", min_value=1, max_value=500, value=portions, step=1,
                               help="Lo que calculas vender en un día normal. Los fines de semana se vende más.")
        st.write("**Lo que lleva una porción**")
        columns = st.columns(3)
        amounts = {}
        for index, ingredient in enumerate(ingredients.itertuples()):
            amounts[ingredient.id] = columns[index % 3].number_input(
                f"{ingredient.name} ({ingredient.unit})", min_value=0.0, step=0.01,
                value=float(recipe.get(ingredient.name, 0.0)), key=f"tour_recipe_{ingredient.id}")
        submitted = st.form_submit_button("Agregar a la carta", type="primary", icon=":material/add:")
    if submitted:
        try:
            chosen = {ingredient_id: qty for ingredient_id, qty in amounts.items() if qty > 0}
            if not chosen:
                raise DomainError("Indica al menos un insumo de la receta.")
            _, _, before = build_plan(service, today)
            dish_id = add_demo_dish(service, dish_name, dish_price, chosen, daily, today)
            state.update(dish_id=dish_id, name=dish_name.strip(), daily=int(daily),
                         before=_weekly_by_ingredient(before).to_dict("records"),
                         recipe=[int(i) for i in chosen])
            st.rerun()
        except (DomainError, ValueError) as error:
            st.error(str(error))


def _sell_dish(service, today, build_plan, state, switch_workspace):
    name = state["name"]
    st.subheader(f"{name} ya tiene ventas")
    history = demo_dish_sales(service)
    history = history[(history["dish"] == name)
                      & (history["date"].dt.date > today - timedelta(days=28))]
    if not history.empty:
        sales_chart(history, color="#2e6b4f", height=220)
        st.caption(f"Ventas de ejemplo de las últimas cuatro semanas: {history.portions.mean():.0f} "
                   "porciones al día en promedio, más los sábados y domingos.")
    stock = service.stock(today)
    stock = stock[stock["ingredient_id"].isin(state["recipe"])]
    st.subheader("Véndelo ahora")
    st.write("Anota una venta como lo haría tu cajero. El inventario descuenta solo lo que lleva la receta.")
    with st.form("tour_sale"):
        portions = st.number_input(f"Porciones de {name.lower()} vendidas", min_value=1, max_value=200,
                                   value=8, step=1)
        submitted = st.form_submit_button("Registrar la venta", type="primary", icon=":material/point_of_sale:")
    if submitted:
        try:
            service.record_sale({state["dish_id"]: int(portions)}, today, f"tour-{state['dish_id']}-{portions}")
            state.update(sold=int(portions),
                         stock_before=stock[["ingredient_id", "name", "unit", "available"]].to_dict("records"))
            st.rerun()
        except (DomainError, ValueError) as error:
            st.error(str(error))


def _show_change(service, today, build_plan, state, switch_workspace):
    name = state["name"]
    _, _, plan = build_plan(service, today)
    before = pd.DataFrame(state["before"])
    after = _weekly_by_ingredient(plan)
    change = after.merge(before, on=["ingredient_id", "name", "unit"], how="left",
                         suffixes=("", "_before")).fillna(0)
    change["more"] = change["suggested_quantity"] - change["suggested_quantity_before"]
    change["cost"] = change["estimated_cost"] - change["estimated_cost_before"]
    change = change[change["more"].abs() > 1e-9].sort_values("cost", ascending=False)
    left, right = st.columns([1.2, 1], gap="large")
    with left:
        st.subheader("Así cambió tu lista de la semana")
        if change.empty:
            st.write("Con el stock que tienes, la lista de esta semana no cambió.")
        else:
            item_list([(row.name, ("+" if row.more > 0 else "−") + quantity(abs(row.more), row.unit),
                        ("+" if row.cost > 0 else "−") + soles(abs(row.cost)))
                       for row in change.itertuples()])
            _total("Compras de la semana", f"+{soles(change['cost'].sum())}")
        st.write(f"Nadie tuvo que sacar la cuenta: mise lo calculó con la receta de {name.lower()}, sus "
                 "ventas y lo que ya tienes en el almacén. Cada día que anotas, el pronóstico aprende.")
    with right:
        st.subheader("Y tu inventario ya bajó")
        now = service.stock(today).set_index("ingredient_id")["available"]
        item_list([(row["name"], f"{quantity(row['available'], row['unit'])} → "
                    f"{quantity(now.get(row['ingredient_id'], 0), row['unit'])}", "")
                   for row in state.get("stock_before", [])])
        st.caption(f"Por las {state['sold']} porciones que acabas de vender.")
    st.write("")
    a, b, c = st.columns([1, 1, 1])
    a.button("Ver la lista de compras", type="primary", icon=":material/shopping_basket:",
             on_click=lambda: st.session_state.update(page="Lista de compras"), width="stretch")
    b.button("Probar con otro plato", icon=":material/refresh:", width="stretch",
             on_click=lambda: st.session_state["tour"].clear())
    c.button("Usarlo en mi restaurante", icon=":material/storefront:", width="stretch",
             on_click=switch_workspace, args=("own",))


def landing(preview, public_demo, enter_demo, enter_own):
    """The page a buyer sees first. preview: the demo's plan for the week, by ingredient."""
    left, right = st.columns([1.15, 1], gap="large", vertical_alignment="center")
    with left:
        st.markdown(
            '<section class="mise-hero"><p class="mise-brand-line">mise</p>'
            '<h1>Compra lo justo para mañana.</h1>'
            '<p>mise convierte lo que vendes cada día en una lista de compras: cuánto pollo, cuánta '
            'papa, para qué día y cuánto te va a costar. Sin fórmulas y sin cuaderno de cuentas.</p>'
            '</section>', unsafe_allow_html=True)
        a, b = st.columns(2)
        a.button("Ver el demo", type="primary", icon=":material/play_arrow:", width="stretch",
                 key="landing_demo_top", on_click=enter_demo)
        b.button("Configurar restaurante de prueba" if public_demo else "Comenzar mi restaurante",
                 icon=":material/storefront:", width="stretch", key="landing_own", on_click=enter_own)
    with right, st.container(border=True, key="landing_preview"):
        week = preview[preview["suggested_quantity"] > 0]
        if week.empty:
            st.subheader(f"{DEMO_NAME} no necesita comprar esta semana")
        else:
            st.subheader(f"La lista de esta semana de {DEMO_NAME}")
            week = week.sort_values("estimated_cost", ascending=False)
            item_list([(row.name, quantity(row.suggested_quantity, row.unit), soles(row.estimated_cost))
                       for row in week.head(6).itertuples()])
            if len(week) > 6:
                st.caption(f"y {len(week) - 6} insumos más")
            _total("Total de la semana", soles(week["estimated_cost"].sum()))
        st.caption("Restaurante de ejemplo con tres meses de ventas. Así se ve tu lista.")

    st.markdown('<h2 class="mise-section-title">Comprar a ojo sale caro dos veces</h2>', unsafe_allow_html=True)
    a, b = st.columns(2, gap="large")
    a.markdown("**Lo que sobra, se malogra.** El pollo y el pescado duran uno o dos días. Lo que "
               "compraste de más es plata que ya pagaste y termina en la basura.")
    b.markdown("**Lo que falta, no se vende.** Cuando se acaba el insumo del plato que más sale, el "
               "cliente pide otra cosa o se va. Y la compra de emergencia sale más cara.")

    st.markdown('<h2 class="mise-section-title">Unos minutos al día</h2>', unsafe_allow_html=True)
    a, b, c = st.columns(3, gap="large")
    a.markdown("**Tu carta, una sola vez.** Insumos, platos y cuánto lleva cada porción. "
               "Si ya los tienes en Excel, se cargan de golpe.")
    b.markdown("**Lo que vendiste hoy.** Las porciones de cada plato, como en tu cuaderno. "
               "El inventario se descuenta solo.")
    c.markdown("**Tu lista de mañana.** Qué pedir, cuánto y cuándo, redondeado a cómo compras: "
               "por kilo, por saco o por botella.")

    st.markdown('<h2 class="mise-section-title">Probado antes de llegar a tu cocina</h2>', unsafe_allow_html=True)
    a, b, c = st.columns([1, 1, 1.4], gap="large")
    a.markdown('<p class="mise-figure">41 %</p><p class="mise-figure-label">menos pedidos que no se '
               'pudieron servir</p>', unsafe_allow_html=True)
    b.markdown('<p class="mise-figure">21 %</p><p class="mise-figure-label">menos días con un insumo '
               'agotado</p>', unsafe_allow_html=True)
    c.markdown("Frente a comprar con el promedio de las últimas semanas, en 30 simulaciones de dos años "
               "de una cevichería, un menú criollo y una pollería.")
    c.caption("Tesis USIL 2026 con datos simulados. La merma casi no cambió en esas pruebas, y el "
              "resultado real se mide con las ventas de tu restaurante.")

    st.markdown('<h2 class="mise-section-title">Míralo funcionar en dos minutos</h2>', unsafe_allow_html=True)
    st.write(f"Entra a {DEMO_NAME}, agrega un plato y mira cómo cambia su lista de compras.")
    st.button("Ver el demo", type="primary", icon=":material/play_arrow:", key="landing_demo_bottom",
              on_click=enter_demo)
    st.caption("Datos de prueba independientes por sesión · Montos en soles (S/)" if public_demo
               else "Cada espacio guarda sus datos por separado · Montos en soles (S/)")

