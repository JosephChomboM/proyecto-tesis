"""Plain-language formatting shared by every interface."""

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
