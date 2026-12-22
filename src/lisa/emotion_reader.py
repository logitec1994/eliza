from typing import Dict
import yaml

def read_emotions(file_path: str = None) -> Dict[str, int]:
    try:
        with open(file_path, 'r') as file:
            data = yaml.safe_load(file)
            return data
    except (FileNotFoundError, yaml.YAMLError):
        raise