"""Distribution versions, including the CPU-only XGBoost distribution."""

import importlib.metadata


def installed_version(package):
    distributions = ("xgboost-cpu", "xgboost") if package == "xgboost" else (package,)
    for distribution in distributions:
        try:
            return importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            continue
    raise importlib.metadata.PackageNotFoundError(package)
