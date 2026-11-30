"""Local restaurant administration, backed by durable domain services."""

import os
import tempfile
from datetime import timedelta
from html import escape
from pathlib import Path
from uuid import uuid4

import pandas as pd
import streamlit as st

from restaurante.access import is_public_demo, require_access
from restaurante.calendar import CALENDAR_SOURCES, EVENT_KINDS, holidays_for_year
from restaurante.demo_ui import landing, tour_page, week_by_ingredient
from restaurante.evaluation import rolling_evaluation
from restaurante.forecast import MODEL_NAME, forecast_demand, purchase_plan
from restaurante.presentation import (
    brand,
    checklist,
    context_bar,
    day_label,
    item_list,
    load_styles,
    note,
    page_header,
    quantity,
    sales_chart,
    soles,
)
from restaurante.reports import operation_report, printable_report
from restaurante.research.ui import research_page
from restaurante.seed import demo_dish_sales, seed_demo
from restaurante.service import RestaurantService, business_today
from restaurante.setup_ui import setup_page

st.set_page_config(
    page_title="mise · Compras de cocina", page_icon=":material/restaurant:", layout="wide"
)
load_styles()

LABELS = {
    "id": "Registro",
    "ingredient_id": "Código de insumo",
    "name": "Nombre",
    "unit": "Unidad",
    "cost": "Costo (S/)",
    "pack_size": "Presentación de compra",
    "shelf_life_days": "Vida útil (días)",
    "safety_stock": "Stock de seguridad",
    "active": "Activo",
    "price": "Precio (S/)",
    "quantity": "Cantidad",
    "available": "Disponible",
    "expired": "Vencido",
    "remaining": "Saldo",
    "unit_cost": "Costo unitario (S/)",
    "received_on": "Recepción",
    "expires_on": "Vencimiento",
    "sold_on": "Fecha de venta",
    "total": "Total (S/)",
    "portions": "Porciones",
    "reason": "Motivo",
    "occurred_on": "Fecha",
    "date": "Fecha",
    "predicted": "Demanda prevista",
    "method": "Método",
    "history_days": "Días de historial",
    "demand": "Demanda prevista",
    "eligible_stock": "Stock aprovechable",
    "safety": "Reserva",
    "suggested_quantity": "Compra sugerida",
    "estimated_cost": "Costo estimado (S/)",
    "closing_stock": "Saldo previsto",
    "expired_quantity": "Vencimiento previsto",
    "missing_days": "Días sin datos completos",
    "order_on": "Pedir a más tardar",
    "expected": "Stock esperado",
    "counted": "Stock contado",
    "day": "Fecha",
    "status": "Estado",
    "origin": "Origen",
    "observations": "Observaciones evaluadas",
    "strategy": "Estrategia",
    "mae": "MAE",
    "rmse": "RMSE",
    "bias": "Sesgo (previsto − real)",
    "wape_percent": "WAPE (%)",
    "mape_percent": "MAPE (%) sin ceros",
    "mape_excluded_zeros": "Ceros excluidos del MAPE",
    "is_open": "Día de atención",
    "created_at": "Fecha de cierre (UTC)",
    "is_holiday": "¿Es feriado?",
    "holiday_name": "Feriado",
    "calendar_known": "Calendario nacional verificado",
    "event_name": "Evento especial",
    "event_type": "Tipo de evento",
    "context_used": "Contexto incluido en el modelo",
    "comparable_days": "Antecedentes del contexto",
    "context_label": "Contexto del día",
    "recorded_on": "Registrado el",
    "kind": "Tipo de evento",
    "dish": "Plato",
    "unmet": "Porciones no atendidas",
    "adjustment_id": "Ajuste",
}


def table(frame, filename=None):
    """Keep presentation and exported labels readable without altering service data."""
    if frame.empty:
        st.info("Aún no hay registros para mostrar.")
        return
    display = frame.rename(columns=LABELS)
    if "Estado" in display:
        display["Estado"] = display["Estado"].replace(
            {"complete": "Jornada completa", "closed": "No hubo atención"})
    for column in ("kind", "event_type"):
        if column in frame:
            display[LABELS[column]] = frame[column].replace(EVENT_KINDS)
    if "strategy" in frame:
        display[LABELS["strategy"]] = frame.strategy.replace({
            "auto": "Automático con contexto", "auto_no_context": "Automático sin contexto",
            "mean": "Promedio", "seasonal": "Referencia semanal"})
    monetary = {"cost", "unit_cost", "price", "total", "estimated_cost"}
    quantities = {
        "quantity",
        "available",
        "expired",
        "remaining",
        "safety_stock",
        "pack_size",
        "predicted",
        "demand",
        "eligible_stock",
        "safety",
        "suggested_quantity",
        "closing_stock",
        "expired_quantity",
    }
    config = {
        LABELS.get(column, column): st.column_config.NumberColumn(format="%.2f")
        for column in frame.columns
        if column in monetary
    }
    config.update(
        {
            LABELS.get(column, column): st.column_config.NumberColumn(format="%.3f")
            for column in frame.columns
            if column in quantities
        }
    )
    st.dataframe(display, hide_index=True, width="stretch", column_config=config,
                 height=min(420, 36 * len(display) + 40))
    if filename:
        st.download_button(
            "Descargar tabla",
            display.to_csv(index=False).encode("utf-8-sig"),
            file_name=filename,
            mime="text/csv",
            icon=":material/download:",
            key=f"csv_{filename}",
        )


def request_key(operation):
    key = f"request_{st.session_state['mode']}_{operation}"
    if key not in st.session_state:
        st.session_state[key] = str(uuid4())
    return st.session_state[key]


def complete(message, operation=None):
    if operation:
        st.session_state.pop(f"request_{st.session_state['mode']}_{operation}", None)
    st.session_state["flash"] = message
    st.rerun()


def item_label(item_id, frame):
    row = frame.loc[frame["id"] == item_id].iloc[0]
    return str(row["name"]) + (" · inactivo" if not row.get("active", True) else "")


def go_to(page):
    st.session_state["page"] = page


ALL_DAYS = tuple(range(7))
DAY_NAMES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


@st.cache_data(show_spinner=False, max_entries=24)
def cached_forecast(history, ingredients, origin, horizon, weekdays, events):
    return forecast_demand(history, ingredients, origin, horizon=horizon,
                           operating_weekdays=list(weekdays), events=events)


def build_plan(service, today, horizon=7, lead=0, safety=1.0, weekdays=ALL_DAYS):
    """One place computes the plan, so Hoy and Lista de compras always agree."""
    ingredients = service.ingredients()
    history = service.forecast_history()
    predictions = cached_forecast(history, ingredients, today + timedelta(days=1), horizon,
                                  tuple(weekdays), service.events(include_history=True))
    plan = purchase_plan(predictions, service.lots(), ingredients, safety_factor=safety,
                         lead_time_days=int(lead))
    return history, predictions, plan


def on_day(frame, column, day):
    if frame.empty:
        return frame
    return frame[frame[column].astype(str).str[:10] == day.isoformat()]


def is_closed(service, day):
    closures = service.closures()
    return not closures.empty and day.isoformat() in closures["day"].astype(str).str[:10].tolist()


def purchase_rows(rows):
    return [(row.name, quantity(row.suggested_quantity, row.unit), soles(row.estimated_cost))
            for row in rows.itertuples()]


def today_page(service, today):
    ingredients = service.ingredients()
    page_header(f"Hoy, {day_label(today)}")
    if ingredients.empty:
        st.subheader("Empieza por tu carta")
        st.write("Registra tus insumos, tus platos y cuánto lleva cada plato. Con eso, mise descuenta "
                 "el inventario cuando vendes y calcula qué comprar.")
        st.button("Armar mi carta", type="primary", icon=":material/menu_book:",
                  on_click=go_to, args=("Mi carta",))
        return
    stock = service.stock(today)
    sales = service.sales()
    todays_sales = on_day(sales, "sold_on", today)
    critical = stock[stock["available"] <= stock["safety_stock"]]
    a, b, c = st.columns(3)
    a.metric("Ventas de hoy", soles(todays_sales["total"].sum()) if not todays_sales.empty else soles(0))
    b.metric("Valor de tu inventario", soles((stock["available"] * stock["cost"]).sum()))
    c.metric("Insumos por reponer", len(critical))
    st.write("")
    left, right = st.columns([1.15, 1], gap="large")
    with left, st.container(border=True, key="today_buy"):
        tomorrow = today + timedelta(days=1)
        history, _, plan = build_plan(service, today)
        planned = plan[plan["suggested_quantity"] > 0]
        if planned.empty:
            st.subheader("Mañana no necesitas comprar")
            st.write("Todavía no hay días cerrados. Anota tus ventas y cierra el día: desde el primer "
                     "cierre mise empieza a calcular tus compras." if history.empty else
                     "Con lo que tienes en inventario cubres los próximos siete días.")
        else:
            next_day = pd.to_datetime(planned["date"].min()).date()
            rows = planned[planned["date"] == next_day.isoformat()]
            if next_day == tomorrow:
                st.subheader(f"Para comprar mañana, {day_label(tomorrow, weekday=False)}")
            else:
                st.subheader(f"Próxima compra: {day_label(next_day)}")
                st.caption("Mañana no necesitas comprar nada. Esto es lo que te va a faltar después.")
            item_list(purchase_rows(rows))
            st.markdown(f'<div class="mise-total"><span>Total aproximado</span>'
                        f'<span>{soles(rows["estimated_cost"].sum())}</span></div>',
                        unsafe_allow_html=True)
        st.write("")
        st.button("Ver la lista de la semana", icon=":material/shopping_basket:",
                  on_click=go_to, args=("Lista de compras",))
    with right:
        with st.container(border=True, key="today_day"):
            st.subheader("Tu día")
            purchases_today = on_day(service.purchases(), "received_on", today)
            sold = int(todays_sales["portions"].sum()) if not todays_sales.empty else 0
            closed = is_closed(service, today)
            checklist([
                (sold > 0, "Ventas anotadas",
                 f"{sold} porciones" if sold else "Todavía no anotas ventas de hoy"),
                (not purchases_today.empty, "Compras recibidas",
                 f"{len(purchases_today)} entregas" if not purchases_today.empty else "Ninguna por ahora"),
                (closed, "Día cerrado",
                 "Listo para el pronóstico" if closed else "Ciérralo al terminar el servicio"),
            ])
            st.button("Registrar el día", type="primary", icon=":material/edit_note:",
                      on_click=go_to, args=("Registrar el día",), width="stretch")
        st.subheader("Antes del servicio")
        lots = service.lots()
        near = lots.iloc[0:0]
        if not lots.empty:
            expires = pd.to_datetime(lots["expires_on"]).dt.date
            near = lots[(lots["remaining"] > 0) & (expires >= today)
                        & (expires <= today + timedelta(days=2))]
        item_list([(row.name, quantity(row.remaining, row.unit),
                    "vence hoy" if pd.to_datetime(row.expires_on).date() == today
                    else f"vence el {day_label(pd.to_datetime(row.expires_on).date(), weekday=False)}")
                   for row in near.itertuples()]
                  + [(row.name, quantity(row.available, row.unit), "bajo tu mínimo")
                     for row in critical.itertuples()],
                  empty="Nada vence en los próximos dos días y todos tus insumos están sobre su mínimo.")
    recent = demo_dish_sales(service)
    if not recent.empty:
        recent = recent[recent["date"].dt.date > today - timedelta(days=28)]
    if not recent.empty:
        st.subheader("Lo que vendiste en las últimas cuatro semanas")
        top = recent.groupby("dish")["portions"].sum().sort_values(ascending=False)
        st.caption(f"{int(top.sum())} porciones. El plato que más sale: {top.index[0]}.")
        sales_chart(recent, height=260)


def sales_section(service, day):
    dishes = service.dishes()
    if dishes.empty:
        st.info("Primero registra tus platos y sus recetas en Mi carta.")
        return
    without_recipe = [row.name for row in dishes.itertuples() if service.recipe(row.id).empty]
    if without_recipe:
        st.warning("Sin receta, no se puede vender: " + ", ".join(without_recipe)
                   + ". Complétala en Mi carta → Recetas.")
    with st.form("sales_form", clear_on_submit=True):
        st.write("**¿Cuántas porciones vendiste de cada plato?**")
        st.caption("Anota solo lo que aún no registraste: cada guardado se suma a lo anterior.")
        columns = st.columns(2)
        portions = {}
        for index, row in enumerate(dishes.itertuples()):
            portions[row.id] = columns[index % 2].number_input(
                row.name, min_value=0, value=0, step=1, key=f"sale_portions_{row.id}",
                disabled=row.name in without_recipe, help=f"Precio por porción: {soles(row.price)}")
        submitted = st.form_submit_button("Guardar ventas", type="primary", icon=":material/point_of_sale:")
    if submitted:
        try:
            items = {dish_id: int(value) for dish_id, value in portions.items() if value > 0}
            if not items:
                raise ValueError("Anota al menos una porción vendida.")
            service.record_sale(items, day, request_key("sale"))
            complete(f"Se guardaron {sum(items.values())} porciones. "
                     "El inventario ya descontó lo que lleva cada receta.", "sale")
        except ValueError as error:
            st.error(str(error))
    registered = on_day(service.sales(), "sold_on", day)
    if not registered.empty:
        st.caption(f"Ya anotado este día: {int(registered['portions'].sum())} porciones, "
                   f"{soles(registered['total'].sum())}.")
    with st.expander("¿Te pidieron algo que no pudiste servir?"):
        st.caption("Anótalo si faltó un insumo. No suma ventas ni descuenta inventario, pero le dice "
                   "al pronóstico que ese día se pidió más de lo que se vendió.")
        with st.form("unmet_form"):
            lost_dish = st.selectbox("Plato solicitado", dishes["id"].tolist(),
                                     format_func=lambda x: item_label(x, dishes))
            lost_portions = st.number_input("Porciones no atendidas", min_value=1, step=1)
            reason = st.text_input("Insumo faltante o motivo")
            save_lost = st.form_submit_button("Guardar pedido no atendido")
        if save_lost:
            try:
                service.record_unmet(lost_dish, lost_portions, day, reason, request_key("unmet"))
                complete("Pedido no atendido guardado.", "unmet")
            except ValueError as error:
                st.error(str(error))


def purchases_section(service, day):
    ingredients = service.ingredients()
    if ingredients.empty:
        st.info("Primero registra tus insumos en Mi carta.")
        return
    ingredient_id = st.selectbox("Insumo recibido", ingredients["id"].tolist(),
                                 format_func=lambda x: item_label(x, ingredients), key="purchase_ingredient")
    ingredient = ingredients.loc[ingredients["id"] == ingredient_id].iloc[0]
    pack = float(ingredient["pack_size"])
    input_mode = st.radio("Ingresar cantidad como", ["Unidad de inventario", "Presentaciones"],
                          horizontal=True,
                          captions=[ingredient["unit"], f"de {pack:g} {ingredient['unit']} cada una"])
    with st.form(f"purchase_form_{ingredient_id}"):
        a, b, c = st.columns(3)
        by_unit = input_mode == "Unidad de inventario"
        amount = a.number_input(f"Cantidad recibida ({ingredient['unit']})" if by_unit
                                else "Número de presentaciones", min_value=0.001, value=1.0, step=0.5)
        cost = b.number_input("Costo unitario de esta compra (S/)" if by_unit else "Costo por presentación (S/)",
                              min_value=0.0, value=float(ingredient["cost"]) * (1 if by_unit else pack), step=0.5)
        expires = c.date_input("Vence el", format="DD/MM/YYYY",
                               value=day + timedelta(days=int(ingredient["shelf_life_days"]) - 1))
        submitted = st.form_submit_button("Registrar compra", type="primary", icon=":material/add_shopping_cart:")
    if submitted:
        try:
            if not by_unit:
                amount *= pack
                cost /= pack
            service.receive_purchase(ingredient_id, amount, cost, day, expires, request_key("purchase"))
            complete(f"Entró {quantity(amount, ingredient['unit'])} de {ingredient['name']} al inventario.",
                     "purchase")
        except ValueError as error:
            st.error(str(error))
    received = on_day(service.purchases(), "received_on", day)
    item_list([(row.name, quantity(row.quantity, row.unit), soles(row.total)) for row in received.itertuples()],
              empty="Todavía no anotas compras recibidas este día.")


def losses_section(service, day):
    ingredients = service.ingredients(include_inactive=True)
    if ingredients.empty:
        st.info("Primero registra tus insumos en Mi carta.")
        return
    st.caption("Lo que se malogró, se cayó o se botó. La pérdida normal al pelar o limpiar ya está en la receta.")
    ingredient_id = st.selectbox("Insumo con merma", ingredients["id"].tolist(),
                                 format_func=lambda x: item_label(x, ingredients), key="waste_ingredient")
    row = ingredients.loc[ingredients["id"] == ingredient_id].iloc[0]
    with st.form("waste_form"):
        a, b = st.columns([1, 2])
        amount = a.number_input(f"Cantidad perdida ({row['unit']})", min_value=0.001, value=0.1, step=0.1)
        reason = b.text_input("Motivo de la merma", placeholder="Ej.: se malogró o se cayó al preparar")
        submitted = st.form_submit_button("Registrar merma", icon=":material/remove_circle:")
    if submitted:
        try:
            service.record_waste(ingredient_id, amount, reason, day, request_key("waste"))
            complete("Merma registrada. El inventario ya está actualizado.", "waste")
        except ValueError as error:
            st.error(str(error))
    lost = on_day(service.waste(), "occurred_on", day)
    item_list([(row.name, quantity(row.quantity, row.unit), row.reason) for row in lost.itertuples()],
              empty="Sin pérdidas anotadas este día.")


def close_section(service, day):
    if is_closed(service, day):
        st.success(f"El {day_label(day)} ya está cerrado. Sus ventas ya cuentan para el pronóstico.")
        return
    sales = on_day(service.sales(), "sold_on", day)
    checklist([
        (not sales.empty, "Ventas",
         f"{int(sales['portions'].sum())} porciones, {soles(sales['total'].sum())}" if not sales.empty
         else "No hay ventas anotadas"),
        (not on_day(service.purchases(), "received_on", day).empty, "Compras recibidas",
         f"{len(on_day(service.purchases(), 'received_on', day))} entregas"),
        (not on_day(service.waste(), "occurred_on", day).empty, "Pérdidas",
         f"{len(on_day(service.waste(), 'occurred_on', day))} registros"),
    ])
    st.caption("Cerrar dice que el día está completo. Desde ahí ya no se puede anotar nada en esa "
               "fecha ni en las anteriores, así que cierra los días en orden.")
    with st.form("close_day"):
        state = st.radio("¿Cómo fue el día?", ["Atendimos y anoté todo", "No abrimos"], horizontal=True)
        confirm = st.checkbox("He revisado los registros y confirmo el cierre")
        submitted = st.form_submit_button("Cerrar el día", type="primary", icon=":material/lock:")
    if submitted:
        if not confirm:
            st.error("Marca la casilla para confirmar que revisaste el día.")
        else:
            try:
                service.close_day(day, "complete" if state.startswith("Atendimos") else "closed")
                complete("Día cerrado. La lista de compras ya usa estas ventas.")
            except ValueError as error:
                st.error(str(error))


def day_page(service, today):
    page_header("Registrar el día",
                "Anota lo que vendiste, lo que llegó y lo que se perdió. Al terminar, cierra el día: "
                "solo los días cerrados alimentan el pronóstico.")
    day = st.columns([1, 2])[0].date_input("Día que estás registrando", value=today, max_value=today,
                                           format="DD/MM/YYYY", key="entry_day")
    if day != today:
        st.caption(f"Estás anotando el {day_label(day)}.")
    tabs = st.tabs(["Ventas", "Compras recibidas", "Pérdidas", "Cerrar el día"])
    for tab, section in zip(tabs, (sales_section, purchases_section, losses_section, close_section), strict=True):
        with tab:
            section(service, day)


def planning(service, today):
    page_header("Lista de compras",
                "Cuánto pedir de cada insumo en los próximos días, según lo que vendes, lo que tienes "
                "y lo que vence.")
    ingredients = service.ingredients()
    if ingredients.empty:
        st.info("Registra tus insumos y ventas para comenzar a planificar.")
        return
    with st.expander("Ajustar el plan"):
        a, b, c = st.columns(3)
        horizon = a.slider("Días a planificar", 1, 7, 7)
        lead = b.number_input("Plazo de entrega del proveedor (días)", min_value=0, max_value=30, value=0,
                              help="0: compras y recibes el mismo día. 1: pides el día anterior.")
        safety = c.number_input("Multiplicador del stock de seguridad", min_value=0.0, max_value=5.0,
                                value=1.0, step=0.25,
                                help="1 mantiene el mínimo de cada insumo; 0 planifica sin reserva.")
        attention = st.multiselect("Días que atiendes", DAY_NAMES, default=DAY_NAMES)
    calendar_controls(service, today)
    history, predictions, plan = build_plan(service, today, horizon, lead, safety,
                                            tuple(DAY_NAMES.index(d) for d in attention))
    planned = plan[plan["suggested_quantity"] > 0]

    notices = []
    if history.empty:
        notices.append("Aún no hay días cerrados: la lista solo repone tu stock mínimo. Anota tus "
                       "ventas y cierra el día para que el pronóstico aprenda.")
    elif not predictions.empty and predictions["missing_days"].max() > 0:
        notices.append("Hay días sin cerrar en tu historial; el pronóstico usa el último dato conocido.")
    if not is_closed(service, today):
        notices.append("Hoy sigue abierto, así que el stock aún puede cambiar. Revisa la lista otra vez "
                       "después de cerrar el día.")
    special = predictions[predictions.is_holiday | predictions.event_type.ne("")]
    if not special[special.is_open & (~special.context_used | special.comparable_days.lt(3))].empty:
        notices.append("Viene un feriado o evento con pocos antecedentes: revisa esas cantidades a mano.")
    if not predictions.calendar_known.all():
        notices.append("Hay fechas fuera del calendario de feriados verificado (2024–2026).")
    if not planned.empty and (planned["order_on"] < today.isoformat()).any():
        st.error("Con ese plazo de entrega, parte de la lista debió pedirse antes de hoy. Revisa si tu "
                 "proveedor puede entregar urgente.")
    if notices:
        st.markdown("**Ten en cuenta**\n" + "\n".join(f"- {text}" for text in notices))

    a, b, c = st.columns(3)
    a.metric("Compra estimada para el periodo", soles(plan["estimated_cost"].sum()))
    b.metric("Insumos para comprar", int(planned["ingredient_id"].nunique()))
    next_order = pd.to_datetime(planned["order_on"].min()).date() if not planned.empty else None
    c.metric("Próximo pedido", day_label(next_order, weekday=False) if next_order else "—")

    if planned.empty:
        if history.empty or predictions["history_days"].eq(0).any():
            st.write("No hay información suficiente para asegurar que el stock cubra la demanda.")
        else:
            st.write("Con tu inventario actual no necesitas comprar nada en estos días.")
    else:
        for day, rows in planned.groupby("date", sort=True):
            date = pd.to_datetime(day).date()
            order_on = pd.to_datetime(rows["order_on"].iloc[0]).date()
            context = rows["context_label"].iloc[0]
            notes = [f"pedir hasta el {day_label(order_on)}"] if order_on != date else []
            notes += [context] if context and context != "Día habitual" else []
            notes.append(soles(rows["estimated_cost"].sum()))
            st.markdown(f'<div class="mise-day"><strong>{escape(day_label(date).capitalize())}</strong>'
                        f'<span>{escape(" · ".join(notes))}</span></div>',
                        unsafe_allow_html=True)
            item_list(purchase_rows(rows))
        export = planned[["order_on", "date", "name", "suggested_quantity", "unit", "estimated_cost",
                          "context_label"]].rename(columns=LABELS)
        st.download_button("Descargar la lista (CSV)", export.to_csv(index=False).encode("utf-8-sig"),
                           file_name="plan_de_compras.csv", mime="text/csv", icon=":material/download:")

    st.subheader("Por qué estas cantidades")
    method = ", ".join(sorted(set(predictions["method"].astype(str)))) if not predictions.empty else MODEL_NAME
    st.write(f"Cada cantidad es el consumo previsto del día, más tu stock mínimo, menos lo que ya tienes "
             f"y no vence antes, redondeado a la presentación en que compras. El consumo previsto lo "
             f"calcula {MODEL_NAME} con tus días cerrados: aprende qué se vende más según el día de la "
             f"semana, los feriados y tus eventos. Con menos de 56 días de historia usa la semana "
             f"anterior o tu promedio. Método usado ahora: {method}.")
    note("Cómo se probó",
         "En 30 simulaciones de dos años, comprar según este pronóstico redujo en 21 % los días en que "
         "faltaba un insumo y en 41 % los pedidos que no se pudieron servir. La merma casi no cambió. "
         "Son datos simulados: la precisión real se mide con las ventas de tu restaurante.")
    if not predictions.empty:
        named = predictions.merge(ingredients[["id", "name", "unit"]], left_on="ingredient_id",
                                  right_on="id", how="left").drop(columns="id")
        ingredient_id = st.selectbox("Consumo previsto de", ingredients["id"].tolist(),
                                     format_func=lambda x: item_label(x, ingredients), key="forecast_ingredient")
        unit = ingredients.loc[ingredients["id"] == ingredient_id, "unit"].iloc[0]
        st.bar_chart(named[named["ingredient_id"] == ingredient_id], x="date", y="predicted",
                     color="#2e6b4f", x_label="Fecha", y_label=f"Consumo previsto ({unit})")
    with st.expander("Ver el cálculo completo"):
        table(plan[["order_on", "date", "name", "suggested_quantity", "unit", "estimated_cost",
                    "context_label", "demand", "eligible_stock", "safety", "closing_stock",
                    "expired_quantity"]], "detalle_plan_de_compras.csv")
    with st.expander("¿Qué tan acertado es con mis datos?"):
        st.caption("Compara el pronóstico con lo que realmente vendiste en tres semanas pasadas, "
                   "sin mirar datos futuros. Necesita 56 días cerrados por insumo. WAPE y MAPE son el "
                   "error en porcentaje: más bajo es mejor. El estudio obtuvo 22,7 % de MAPE.")
        if st.button("Evaluar con historial disponible"):
            with st.spinner("Comparando pronósticos sin utilizar datos futuros..."):
                summary, detail = rolling_evaluation(history, ingredients,
                                                     events=service.events(include_history=True),
                                                     compare_context=True)
            if summary.empty:
                st.info("Todavía no hay suficientes días cerrados para evaluar.")
            else:
                table(summary.merge(ingredients[["id", "name", "unit"]], left_on="ingredient_id",
                                    right_on="id"), "evaluacion.csv")
                table(detail, "predicciones_evaluadas.csv")


def inventory(service, today):
    page_header("Inventario", "Lo que tienes hoy. Lo vencido no cuenta como disponible.")
    stock = service.stock(today)
    if stock.empty:
        st.info("Tu inventario aparecerá cuando registres insumos y su primera compra.")
        return
    a, b, c = st.columns(3)
    a.metric("Insumos registrados", len(stock))
    b.metric("Insumos sin stock", int(stock.available.le(0).sum()))
    c.metric("Insumos con saldo vencido", int(stock.expired.gt(0).sum()))
    query = st.text_input("Buscar insumo", placeholder="Ej.: arroz, pollo o aceite")
    visible = stock[stock["name"].str.contains(query, case=False, regex=False)]
    table(visible[["name", "unit", "available", "expired", "safety_stock", "cost"]], "stock.csv")
    if stock.expired.gt(0).any():
        st.write("Hay saldo vencido. Retíralo para que quede registrado como merma.")
        if st.button("Retirar lo vencido", icon=":material/event_busy:"):
            try:
                service.expire_stock(today)
                complete("Lo vencido salió del inventario y quedó como merma.")
            except ValueError as error:
                st.error(str(error))
    with st.expander("Lotes y vencimientos"):
        table(service.lots(), "lotes.csv")
    ingredients = service.ingredients(include_inactive=True)
    with st.expander("Corregir con un conteo físico"):
        st.caption("Cuenta solo producto utilizable. Si falta, la diferencia queda como merma; si sobra, "
                   "entra un lote de ajuste al costo de referencia.")
        with st.form("count_form"):
            counted_id = st.selectbox("Insumo contado", ingredients["id"].tolist(),
                                      format_func=lambda x: item_label(x, ingredients))
            counted = st.number_input("Cantidad utilizable contada (unidad de inventario)", min_value=0.0, step=0.1)
            count_reason = st.text_input("Motivo del ajuste")
            count_expiry = st.date_input("Vencimiento del excedente encontrado", value=today, format="DD/MM/YYYY")
            confirm = st.checkbox("Confirmo que revisé el conteo físico")
            count_save = st.form_submit_button("Guardar ajuste de inventario")
        if count_save:
            if not confirm:
                st.error("Confirma el conteo antes de guardar.")
            else:
                try:
                    service.adjust_stock(counted_id, counted, today, count_reason, count_expiry,
                                         request_key("adjustment"))
                    complete("Conteo registrado.", "adjustment")
                except ValueError as error:
                    st.error(str(error))
        table(service.adjustments(), "ajustes.csv")
    with st.expander("Historial de mermas"):
        table(service.waste(), "mermas.csv")


def catalog(service, today):
    page_header("Mi carta",
                "Tus insumos, tus platos y cuánto lleva cada plato. La receta es lo que permite descontar "
                "el inventario al vender y convertir ventas de platos en compras de insumos.")
    all_ingredients = service.ingredients(include_inactive=True)
    all_dishes = service.dishes(include_inactive=True)
    st.caption(f"{len(all_ingredients)} insumos · {len(all_dishes)} platos")
    ingredients_tab, dishes_tab, recipe_tab, import_tab = st.tabs(
        ["Insumos", "Platos", "Recetas", "Cargar desde Excel o CSV"])
    with ingredients_tab:
        ingredient_form(service, all_ingredients)
    with dishes_tab:
        dish_form(service, all_dishes)
    with recipe_tab:
        recipe_form(service, all_dishes, all_ingredients)
    with import_tab:
        setup_page(service, today, header=False)


def ingredient_form(service, all_ingredients):
    selected = st.selectbox("Insumo a editar", [None] + all_ingredients["id"].tolist(),
                            format_func=lambda x: "Nuevo insumo" if x is None else item_label(x, all_ingredients),
                            key="ingredient_edit")
    row = all_ingredients.loc[all_ingredients["id"] == selected].iloc[0] if selected is not None else {}
    with st.form(f"ingredient_form_{selected}"):
        a, b = st.columns([2, 1])
        name = a.text_input("Nombre del insumo", value=row.get("name", ""))
        units = ["kg", "g", "L", "ml", "unidad"]
        current_unit = row.get("unit", "kg")
        if current_unit not in units:
            units.append(current_unit)
        unit = b.selectbox("Unidad de inventario", units, index=units.index(current_unit))
        a, b = st.columns(2)
        cost = a.number_input("Costo de referencia por unidad (S/)", min_value=0.0,
                              value=float(row.get("cost", 0)), step=0.5)
        pack = b.number_input("Cantidad por presentación de compra", min_value=0.001,
                              value=float(row.get("pack_size", 1)), step=0.5,
                              help="Saco de arroz de 50 kg → 50. Botella de 900 ml con inventario en L → 0.9.")
        a, b = st.columns(2)
        shelf = a.number_input("Vida útil en días", min_value=1, value=int(row.get("shelf_life_days", 3)), step=1,
                               help="Incluye el día en que llega: 1 significa que vence ese mismo día.")
        safety = b.number_input("Stock de seguridad (unidad de inventario)", min_value=0.0,
                                value=float(row.get("safety_stock", 0)), step=0.5,
                                help="Lo mínimo que quieres tener siempre. La lista de compras lo repone.")
        active = st.checkbox("Insumo activo", value=bool(row.get("active", True)),
                             help="Desactivar lo oculta sin borrar su historial.")
        submitted = st.form_submit_button("Guardar insumo", type="primary", icon=":material/save:")
    if submitted:
        try:
            item_id = service.save_ingredient(name, unit, cost, pack, shelf, safety, ingredient_id=selected)
            service.set_ingredient_active(item_id, active)
            complete("Insumo guardado.")
        except ValueError as error:
            st.error(str(error))
    table(all_ingredients, "insumos.csv")


def dish_form(service, all_dishes):
    selected = st.selectbox("Plato a editar", [None] + all_dishes["id"].tolist(),
                            format_func=lambda x: "Nuevo plato" if x is None else item_label(x, all_dishes),
                            key="dish_edit")
    row = all_dishes.loc[all_dishes["id"] == selected].iloc[0] if selected is not None else {}
    with st.form(f"dish_form_{selected}"):
        a, b = st.columns([2, 1])
        name = a.text_input("Nombre del plato", value=row.get("name", ""))
        price = b.number_input("Precio de venta (S/)", min_value=0.0, value=float(row.get("price", 0)), step=1.0)
        active = st.checkbox("Plato activo", value=bool(row.get("active", True)))
        submitted = st.form_submit_button("Guardar plato", type="primary", icon=":material/save:")
    if submitted:
        try:
            dish_id = service.save_dish(name, price, dish_id=selected)
            service.set_dish_active(dish_id, active)
            complete("Plato guardado. Ahora define su receta.")
        except ValueError as error:
            st.error(str(error))
    table(all_dishes, "platos.csv")


def recipe_form(service, all_dishes, all_ingredients):
    if all_dishes.empty or all_ingredients.empty:
        st.info("Registra al menos un plato y un insumo para crear una receta.")
        return
    dish_id = st.selectbox("Receta del plato", all_dishes["id"].tolist(),
                           format_func=lambda x: item_label(x, all_dishes), key="recipe_dish")
    existing = service.recipe(dish_id)
    quantities = dict(zip(existing["ingredient_id"], existing["quantity"], strict=True))
    st.caption("Cuánto de cada insumo lleva una porción, en peso de compra (antes de pelar o limpiar). "
               "200 g se anotan como 0.200 kg. Deja en cero lo que el plato no lleva.")
    with st.form(f"recipe_form_{dish_id}"):
        columns = st.columns(2)
        values = {}
        for index, ingredient in enumerate(all_ingredients.itertuples()):
            values[ingredient.id] = columns[index % 2].number_input(
                f"{ingredient.name} ({ingredient.unit})" + (" · inactivo" if not ingredient.active else ""),
                min_value=0.0, value=float(quantities.get(ingredient.id, 0)), step=0.01,
                key=f"recipe_{dish_id}_{ingredient.id}")
        submitted = st.form_submit_button("Guardar receta", type="primary", icon=":material/save:")
    if submitted:
        try:
            service.set_recipe(dish_id, {i: q for i, q in values.items() if q > 0})
            complete("Receta guardada. Las ventas anteriores conservan su consumo original.")
        except ValueError as error:
            st.error(str(error))


def calendar_controls(service, today):
    with st.expander("Feriados y eventos especiales"):
        st.write("Los feriados nacionales se reconocen por fecha. No significan que el restaurante "
                 "cierre ni que deba comprar más: el efecto se aprende de sus antecedentes.")
        year_options = sorted(CALENDAR_SOURCES)
        year = st.selectbox("Año del calendario peruano", year_options,
                            index=year_options.index(today.year) if today.year in year_options else len(year_options)-1)
        holidays = holidays_for_year(year)
        table(pd.DataFrame([{"date": day.isoformat(), "holiday_name": name}
                            for day, name in sorted(holidays.items())]), f"feriados_peru_{year}.csv")
        st.markdown(f"[Fuente del calendario {year}]({CALENDAR_SOURCES[year]})")
        st.caption("Calendario incorporado: 2024–2026. No incluye automáticamente días no laborables "
                   "compensables del sector público ni feriados regionales. Puedes declarar una fecha local aquí.")
        st.write("**Anota una promoción, reserva o cierre**")
        st.caption("Un evento por fecha; guardar de nuevo esa fecha lo actualiza. Es contexto para el "
                   "pronóstico: no registra ventas, pedidos ni compras. Una reserva no añade porciones automáticamente.")
        with st.form("calendar_event_form"):
            a, b = st.columns(2)
            event_day = a.date_input("Fecha del evento", value=today+timedelta(days=1), format="DD/MM/YYYY")
            kind = b.selectbox("Tipo de evento especial", list(EVENT_KINDS), format_func=EVENT_KINDS.get)
            name = st.text_input("Descripción del evento", max_chars=200,
                                 placeholder="Ej.: promoción de almuerzos o cierre por mantenimiento")
            submitted = st.form_submit_button("Guardar evento")
        if submitted:
            try:
                service.save_event(event_day, kind, name)
                complete("Evento guardado. El plan ya considera el contexto registrado.")
            except ValueError as error:
                st.error(str(error))
        registered = service.events()
        if not registered.empty:
            st.write("**Eventos registrados**")
            table(registered[["day", "kind", "name", "recorded_on"]], "eventos_especiales.csv")
            labels = {int(row.id): f"{row.day} · {row['name']}" for _, row in registered.iterrows()}
            selected = st.selectbox("Evento que deseas retirar", list(labels), format_func=labels.get)
            if st.button("Retirar evento"):
                event = registered.loc[registered.id == selected].iloc[0]
                service.save_event(event.day, "cancelled", "Evento retirado")
                complete("Evento retirado del plan. Se conserva el historial de cambios.")


def reports(service, today):
    page_header("Reportes", "Elige un periodo y revisa lo registrado en ventas, compras y pérdidas.")
    with st.container(border=True):
        a, b = st.columns(2)
        start = a.date_input("Desde", value=today - timedelta(days=6), max_value=today, format="DD/MM/YYYY")
        end = b.date_input("Hasta", value=today, max_value=today, format="DD/MM/YYYY")
    if start > end:
        st.error("La fecha final debe ser igual o posterior a la inicial.")
        return
    if (end - start).days > 730:
        st.info("Selecciona un periodo de hasta 731 días para consultar el reporte.")
        return
    report = operation_report(service, start, end)
    st.caption(f"Periodo: {start:%d/%m/%Y} al {end:%d/%m/%Y} · Importes en soles (S/)")
    a, b, c = st.columns(3)
    a.metric("Ventas registradas", f"S/ {report['sales_amount']:,.2f}")
    b.metric("Compras recibidas", f"S/ {report['purchase_amount']:,.2f}")
    c.metric("Costo de mermas", f"S/ {report['waste_amount']:,.2f}")
    note("Cómo interpretar estos importes",
         "Las ventas son ingresos registrados y las compras son recepciones valorizadas. "
         "No son una utilidad ni un balance. Las mermas incluyen ajustes de conteo con su motivo.")
    a, b, c = st.columns(3)
    a.metric("Porciones vendidas", report["sold_portions"])
    b.metric("Porciones no atendidas", report["unmet_portions"])
    c.metric("Jornadas completas", report["complete_days"])
    if not report["historical_sales"].empty:
        st.info(f"Este periodo también contiene {int(report['historical_sales'].portions.sum())} porciones "
                "de ventas históricas importadas. Se consultan en Detalle y descargas; alimentan el "
                "pronóstico y no están sumadas a estos ingresos operativos.")
    if report["complete_days"] == 0:
        st.warning("No hay jornadas operativas confirmadas completas en este periodo. Los totales reflejan "
                   "lo registrado, pero podrían estar incompletos. Cierra esos días en Registrar el día.")
    if st.session_state["mode"] == "Demostración":
        st.info("El historial sintético sirve para pronosticar; no representa ventas operativas. "
                "Aquí verás las compras de ejemplo y las operaciones que registres en esta sesión.")
    st.download_button("Descargar reporte para imprimir", printable_report(
        report, start, end, st.session_state["mode"], LABELS).encode("utf-8"),
        file_name=f"reporte-mise-{start}-{end}.html", mime="text/html",
        icon=":material/print:")
    st.caption("Abre el archivo descargado en tu navegador y usa Imprimir → Guardar como PDF.")
    overview, movements, glossary = st.tabs(["Resumen del periodo", "Detalle y descargas", "Qué significa cada dato"])
    with overview:
        st.subheader("Ventas registradas por día")
        if report["sales"].empty:
            st.info("Todavía no hay ventas registradas en este periodo. Anota ventas "
                    "en Registrar el día para consultar su evolución aquí.")
        else:
            st.bar_chart(report["daily"], x="date", y="total", color="#087f8c",
                         x_label="Fecha", y_label="Ventas registradas (S/)")
            st.caption("Un día sin registros aparece con S/ 0; no confirma que el restaurante no atendiera.")
        st.subheader("Mermas por insumo")
        waste = report["waste"]
        if waste.empty:
            st.info("No se registraron mermas en el periodo seleccionado.")
        else:
            grouped = waste.groupby(["name", "unit"], as_index=False)[["quantity", "cost"]].sum()
            table(grouped.sort_values("cost", ascending=False), "mermas_por_insumo.csv")
    with movements:
        category = st.selectbox("Qué deseas revisar", ["Ventas", "Compras", "Mermas", "Pedidos no atendidos", "Cierres", "Ventas históricas importadas"])
        key = {"Ventas": "sales", "Compras": "purchases", "Mermas": "waste",
               "Pedidos no atendidos": "unmet", "Cierres": "closures",
               "Ventas históricas importadas": "historical_sales"}[category]
        st.subheader(category)
        table(report[key], f"reporte_{key}_{start}_{end}.csv")
    with glossary:
        st.markdown(
            "- **Ventas registradas:** suma de los precios guardados al vender.\n"
            "- **Compras recibidas:** cantidad recibida por costo unitario; excluye excedentes de conteo.\n"
            "- **Costo de mermas:** valor del inventario perdido según sus lotes.\n"
            "- **Pedidos no atendidos:** solicitudes reales que no se pudieron servir; no generan ingresos.\n"
            "- **Jornadas completas:** días revisados y cerrados en Registrar el día.\n"
            "- **Pronóstico:** consumo estimado futuro; se consulta en Lista de compras.\n"
            "- **Inventario actual:** disponible hoy; se consulta en Inventario y no es un saldo histórico."
        )


PAGES = {
    "Hoy": today_page,
    "Registrar el día": day_page,
    "Lista de compras": planning,
    "Inventario": inventory,
    "Mi carta": catalog,
    "Reportes": reports,
    "Estudio de la tesis": research_page,
}
DEMO = "Demostración"


def own_mode(public_demo):
    return "Prueba vacía" if public_demo else "Mi restaurante"


def data_directory(public_demo):
    if public_demo:
        if "demo_directory" not in st.session_state:
            st.session_state["demo_directory"] = tempfile.TemporaryDirectory(prefix="mise-demo-")
        data_dir = Path(st.session_state["demo_directory"].name)
    else:
        data_dir = Path(os.environ.get("RESTAURANTE_DATA_DIR", Path(__file__).parent / "data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def workspace_service(mode, public_demo):
    name = "demo.sqlite3" if mode == DEMO else "restaurant.sqlite3"
    return RestaurantService(data_directory(public_demo) / name)


def switch_workspace(target):
    """Callback: move between the demo and the owner's space, starting each one fresh."""
    public_demo = is_public_demo()
    mode = DEMO if target == "demo" else own_mode(public_demo)
    for key in list(st.session_state):
        if key not in {"access_grant", "demo_directory"}:
            del st.session_state[key]
    st.session_state.update(mode=mode, workspace_mode=mode,
                            page="Recorrido" if mode == DEMO else "Mi carta")


def reset_demo(path):
    """Callback: delete the demo database so the next run seeds it again."""
    for suffix in ("", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    st.session_state.pop("tour", None)
    st.session_state["page"] = "Recorrido"
    st.session_state["flash"] = "La demostración volvió a empezar."


def start_screen(public_demo, today):
    demo = workspace_service(DEMO, public_demo)
    seed_demo(demo, today=today)
    _, _, plan = build_plan(demo, today)
    landing(week_by_ingredient(plan), public_demo,
            enter_demo=lambda: switch_workspace("demo"), enter_own=lambda: switch_workspace("own"))


def main():
    if not require_access():
        return
    public_demo = is_public_demo()
    today = business_today()
    if public_demo and st.session_state.get("mode") not in {None, DEMO, "Prueba vacía"}:
        st.session_state["mode"] = DEMO
    if "mode" not in st.session_state:
        start_screen(public_demo, today)
        return
    mode = st.session_state["mode"]
    pages = ({"Recorrido": tour_page} if mode == DEMO else {}) | PAGES
    if st.session_state.get("page") not in pages:
        st.session_state["page"] = next(iter(pages))
    service = workspace_service(mode, public_demo)
    with st.sidebar:
        brand()
        page = st.radio("Tu operación", list(pages), key="page", label_visibility="collapsed")
        st.divider()
        st.session_state.setdefault("workspace_mode", mode)
        st.selectbox("Espacio de trabajo", [DEMO, own_mode(public_demo)], key="workspace_mode",
                     on_change=lambda: switch_workspace(
                         "demo" if st.session_state["workspace_mode"] == DEMO else "own"))
        if mode == DEMO:
            st.button("Reiniciar demostración", icon=":material/restart_alt:",
                      on_click=reset_demo, args=(service.db_path,))
        st.download_button("Descargar respaldo", data=service.backup(), icon=":material/backup:",
                           file_name=f"respaldo-{service.db_path.stem}-{today}.sqlite3",
                           mime="application/vnd.sqlite3")
    if mode == DEMO:
        seed_demo(service, today=today)
    context_bar(mode, today.strftime("%d/%m/%Y"))
    if public_demo:
        st.caption("Demostración pública: tu espacio está separado del de otros visitantes y se borra al "
                   "cerrar la sesión. No ingreses datos reales.")
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    if page == "Recorrido":
        tour_page(service, today, build_plan, switch_workspace)
    else:
        pages[page](service, today)


main()
