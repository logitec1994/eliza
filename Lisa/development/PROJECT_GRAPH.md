# Граф Связей Проекта (PROJECT_GRAPH)

Данный документ описывает взаимосвязи между ключевыми компонентами Lisa и как они взаимодействуют согласно архитектуре.

## 🧱 Основные Блоки
*   **Orchestrator (Dialogue Manager):** Дирижер всего процесса.
*   **Layer 1 Components:** Предоставляют входной контекст (состояние Lisa).
*   **Layer 2 Components:** Предоставляют внешние знания и инструменты (Memory, Tools, Agents).
*   **Layer 3 Components:** Обрабатывают, синтезируют и генерируют ответ.
*   **Layer 4 Components:** Управляют автономностью и фоновой работой.
*   **Task Manager/Event Bus:** Сердце фоновой логики и источник истины о событиях.
*   **LLM Client:** Техническое взаимодействие с моделью.

## 🔗 Ключевые Связи
*   **Входящий запрос:** [User] -> [Dialogue Manager] -> [Orchestrator]
*   **Контекст:** [Layer 1 & Layer 2] -> [Orchestrator] -> [Context Builder] -> [LLM]
*   **Ответ:** [LLM] -> [Layer 3] -> [Output Interface]
*   **Автономия:** [Layer 4] <-> [Task Manager] <-> [Event Bus]
*   **Безопасность:** [LLM/Layer 3] -> [Permission/Confirmation Manager] -> [Python Execution]

**Визуальное представление:**
[Layer 1 & 2] <--> [Orchestrator] <--> [Layer 3]
^
|
[Layer 4] <--> [Task Manager] <--> [Event Bus]
