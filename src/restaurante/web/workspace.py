"""Who is visiting, which restaurant they are looking at, and the plan they see.

The web layer never holds business rules: it picks the right database for the visitor
and asks the services. Public demo visitors each get a temporary database of their own.
"""

import hashlib
import hmac
import os
import shutil
import tempfile
import time
from collections import OrderedDict
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from ..forecast import forecast_demand, purchase_plan
from ..seed import seed_demo
from ..service import RestaurantService

DEMO = "demo"
OWN = "propio"
PUBLIC_ROOT = Path(tempfile.gettempdir()) / "mise-web-demo"
PUBLIC_MAX_AGE = 24 * 3600


def is_public_demo():
    return os.environ.get("RESTAURANTE_PUBLIC_DEMO", "").lower() == "true"


def own_label():
    return "Restaurante de prueba" if is_public_demo() else "Mi restaurante"


def access_state(session):
    """'open', 'login' or 'disabled', mirroring the Streamlit access gate."""
    if is_public_demo():
        return "open"
    expected = os.environ.get("RESTAURANTE_ACCESS_PASSWORD", "")
    hosted = os.environ.get("RENDER", "").lower() == "true"
    if not expected and not hosted:
        return "open"
    if len(expected) < 16:
        return "disabled"
    fingerprint = hashlib.sha256(expected.encode()).hexdigest()
    return "open" if hmac.compare_digest(session.get("access_grant", ""), fingerprint) else "login"


def grant_access(session, password):
    expected = os.environ.get("RESTAURANTE_ACCESS_PASSWORD", "")
    if len(expected) >= 16 and hmac.compare_digest(password.encode(), expected.encode()):
        session["access_grant"] = hashlib.sha256(expected.encode()).hexdigest()
        return True
    return False


def _data_dir(session):
    if is_public_demo():
        session.setdefault("visitor", uuid4().hex)
        directory = PUBLIC_ROOT / session["visitor"]
    else:
        directory = Path(os.environ.get("RESTAURANTE_DATA_DIR", Path.cwd() / "data"))
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def service_for(session, mode=None, today=None):
    mode = mode or session.get("mode", DEMO)
    service = RestaurantService(_data_dir(session) / ("demo.sqlite3" if mode == DEMO else "restaurant.sqlite3"))
    if mode == DEMO:
        seed_demo(service, today=today)
    return service


def reset_demo(session):
    path = _data_dir(session) / "demo.sqlite3"
    for suffix in ("", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)


def sweep_public_demos():
    """Public demo databases are temporary: drop the ones nobody touched for a day."""
    if not PUBLIC_ROOT.exists():
        return
    limit = time.time() - PUBLIC_MAX_AGE
    for directory in PUBLIC_ROOT.iterdir():
        if directory.is_dir() and directory.stat().st_mtime < limit:
            shutil.rmtree(directory, ignore_errors=True)


_FORECASTS = OrderedDict()


def _fingerprint(*frames):
    digest = hashlib.sha256()
    for frame in frames:
        digest.update(frame.to_csv(index=False).encode())
    return digest.hexdigest()


def build_plan(service, today, horizon=7, lead=0, safety=1.0, weekdays=tuple(range(7))):
    """Same plan as the Streamlit app: forecast from tomorrow, then purchases."""
    ingredients = service.ingredients()
    history = service.forecast_history()
    events = service.events(include_history=True)
    origin = today + timedelta(days=1)
    key = (_fingerprint(history, ingredients, events), origin, horizon, tuple(weekdays))
    predictions = _FORECASTS.get(key)
    if predictions is None:
        predictions = forecast_demand(history, ingredients, origin, horizon=horizon,
                                      operating_weekdays=list(weekdays), events=events)
        _FORECASTS[key] = predictions
        while len(_FORECASTS) > 32:
            _FORECASTS.popitem(last=False)
    else:
        _FORECASTS.move_to_end(key)
    plan = purchase_plan(predictions, service.lots(), ingredients, safety_factor=safety,
                         lead_time_days=int(lead))
    return history, predictions, plan


def weekly_by_ingredient(plan):
    return plan.groupby(["ingredient_id", "name", "unit"], as_index=False)[
        ["suggested_quantity", "estimated_cost"]].sum()
