"""Shared presentation helpers; all business rules remain in the domain services."""

from html import escape
from pathlib import Path

import streamlit as st

WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre"]


def day_label(day, weekday=True):
    """'sábado 29 de noviembre': the way an owner says a date out loud."""
    text = f"{day.day} de {MONTHS[day.month - 1]}"
    return f"{WEEKDAYS[day.weekday()]} {text}" if weekday else text


def quantity(value, unit):
    text = f"{value:,.3f}".rstrip("0").rstrip(".")
    return f"{text} {unit}"


def soles(value):
    return f"S/ {value:,.2f}"


def load_styles():
    css = Path(__file__).with_name("interface.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def page_header(title, description=""):
    lead = f'<p class="mise-lead">{escape(description)}</p>' if description else ""
    st.markdown(f'<header class="mise-header"><h1>{escape(title)}</h1>{lead}</header>',
                unsafe_allow_html=True)


def brand():
    st.markdown('<div class="mise-brand"><strong>mise</strong>'
                '<span>Compras de cocina, a tiempo.</span></div>', unsafe_allow_html=True)


def context_bar(mode, date_label):
    label = ("Demostración con datos de ejemplo" if mode == "Demostración" else
             "Restaurante de prueba, temporal" if mode == "Prueba vacía" else "Mi restaurante")
    st.markdown(f'<div class="mise-context"><span>{escape(label)}</span>'
                f'<span>{escape(date_label)}, Lima</span></div>', unsafe_allow_html=True)


def note(title, description):
    st.markdown(f'<aside class="mise-note"><strong>{escape(title)}</strong>'
                f'<p>{escape(description)}</p></aside>', unsafe_allow_html=True)


def item_list(rows, empty=""):
    """A plain list: what, how much, and an optional figure on the right.

    rows: iterable of (name, detail, figure). Everything is escaped.
    """
    rows = list(rows)
    if not rows:
        if empty:
            st.caption(empty)
        return
    items = "".join(
        f'<li><span class="mise-item-name">{escape(str(name))}</span>'
        f'<span class="mise-item-detail">{escape(str(detail))}</span>'
        f'<span class="mise-item-figure">{escape(str(figure))}</span></li>'
        for name, detail, figure in rows)
    st.markdown(f'<ul class="mise-list">{items}</ul>', unsafe_allow_html=True)


def checklist(rows):
    """rows: iterable of (done, label, detail)."""
    items = "".join(
        f'<li class="{"is-done" if done else "is-pending"}">'
        f'<span class="mise-check" aria-hidden="true"></span>'
        f'<span><strong>{escape(label)}</strong><small>{escape(detail)}</small></span>'
        f'<span class="mise-visually-hidden">{"hecho" if done else "pendiente"}</span></li>'
        for done, label, detail in rows)
    st.markdown(f'<ul class="mise-checklist">{items}</ul>', unsafe_allow_html=True)


def welcome():
    st.markdown(
        '<section class="mise-welcome"><h1>Sabe qué comprar mañana.</h1>'
        '<p>Anotas lo que vendes cada día y mise lleva tu inventario. Con esas ventas calcula '
        'cuánto pedir de cada insumo y cuándo, para que no te falte lo que más sale.</p></section>',
        unsafe_allow_html=True,
    )


def sales_chart(frame, color=None, height=240):
    """Daily portions as bars, one per day, with readable day labels."""
    import altair as alt

    bars = alt.Chart(frame).mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2).encode(
        x=alt.X("yearmonthdate(date):O", title=None,
                axis=alt.Axis(format="%d/%m", labelAngle=0, labelOverlap=True)),
        y=alt.Y("sum(portions):Q", title="Porciones"),
        tooltip=[alt.Tooltip("yearmonthdate(date):T", title="Día", format="%d/%m/%Y"),
                 alt.Tooltip("dish:N", title="Plato"), alt.Tooltip("portions:Q", title="Porciones")],
    )
    if color:
        bars = bars.mark_bar(color=color, cornerRadiusTopLeft=2, cornerRadiusTopRight=2)
    else:
        bars = bars.encode(color=alt.Color("dish:N", title=None, legend=alt.Legend(orient="bottom")))
    st.altair_chart(bars.properties(height=height), use_container_width=True)
