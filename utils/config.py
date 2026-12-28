from pathlib import Path
import yaml


def load_config():
    config_path = Path(__file__).resolve().parent.parent / "config.yaml"

    with config_path.open("r", encoding="utf-8") as file:
        return yaml.safe_load(file)


def get_rcaeval_path():
    project_root = Path(__file__).resolve().parent.parent
    path = Path(load_config()["rcaeval_path"]).expanduser()

    if not path.is_absolute():
        path = project_root / path

    return path.resolve()


def get_dataset_path():
    return get_rcaeval_path() / "data" / "re2-ob" / "checkoutservice_cpu"/ "1"