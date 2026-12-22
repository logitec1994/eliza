import asyncio
from pathlib import Path
from .emotion_reader import read_emotions

def get_effects_data(catalog_data: dict):
    return catalog_data.get("effects", {})

def get_emotions_data(emotions_data: dict):
    return emotions_data.get("emotions", {})

def get_emotions_modifier(catalog: dict, effect: str) -> dict:
    return catalog[effect]['modifiers']

def apply_effect_modifiers(base_emotions: dict, effect_modifiers: dict) -> dict:
    """
    Calculates the final emotion state by applying effect modifiers to base emotions.
    """
    modified_emotions = {}
    
    for emotion, base_value in base_emotions.items():
        # Get the modifier, default to 0 if the emotion is not affected by this effect
        modifier = effect_modifiers.get(emotion, 0)
        
        # Apply the modification
        new_value = base_value + modifier
        modified_emotions[emotion] = new_value
        
    return modified_emotions


async def async_main():
    # Path assumptions: config files are in the root or known location relative to the project.
    # Assuming they are accessible via standard relative paths for this implementation.
    BASE_DIR = Path(__file__).resolve().parent

    emotion_path = BASE_DIR / "emotions.yaml"
    catalog_path = BASE_DIR / "effects_catalog.yaml"

    # Load data asynchronously
    try:
        emotions_data = read_emotions(emotion_path)
        catalog_data = read_emotions(catalog_path)
    except FileNotFoundError as e:
        print(f"Error loading config files: {e}")
        return

    
    effects_data = get_effects_data(catalog_data)
    emotions_data = get_emotions_data(emotions_data)

    print(f"Base emotions: {emotions_data}")

    # 1. Получаем модификаторы для эффекта "praise"
    praise_modifiers = get_emotions_modifier(effects_data, "praise")
    print(f"Modifiers for 'praise': {praise_modifiers}") # Вывод модификаторов

    # 2. Применяем модификаторы к базовым эмоциям
    final_emotions = apply_effect_modifiers(emotions_data, praise_modifiers)
    
    # 3. Выводим результат
    print(f"Final emotions after 'praise': {final_emotions}")



def main():
    asyncio.run(async_main())

if __name__ == "__main__":
    main()
