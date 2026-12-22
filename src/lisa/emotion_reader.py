from typing import Dict
from pathlib import Path
import yaml

def read_emotions(file_path: str = None) -> Dict[str, int]:
    """
    Reads emotion data from a YAML file.

    Args:
        file_path: The path to the emotions YAML file.

    Returns:
        A dictionary containing the emotions and their values.

    Raises:
        FileNotFoundError: If the file does not exist.
        yaml.YAMLError: If the file content is not valid YAML.
    """
    if file_path is None:
        # Get the directory of the current module and join it with the filename
        file_path = Path(__file__).parent / "emotions.yaml"

    try:
        with open(file_path, 'r') as file:
            data = yaml.safe_load(file)
            # Assuming the structure is { "emotions": { emotion: value } }
            return data.get("emotions", {})
    except FileNotFoundError:
        print(f"Error: The file {file_path} was not found.")
        raise
    except yaml.YAMLError as e:
        print(f"Error parsing YAML file {file_path}: {e}")
        raise