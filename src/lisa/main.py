from src.lisa.context.context_builder import ContextBuilder
from src.lisa.infrastructure.time_provider import TimeProvider
from src.lisa.database.repositories.tasks_outbox import TaskOutboxRepository
from src.lisa.state_manager import StateManager
from src.lisa.agents.energy_agent import EnergyAgent
from src.lisa.infrastructure.llm_client import LLMClient
from src.lisa.memory.manager import MemoryManager
from src.lisa.context.context_builder import load_yaml_data
from src.lisa.memory.manager import Database # Assuming Database is defined elsewhere

# Placeholder for LLMClient initialization
def get_llm_client() -> LLMClient:
    # In a real app, this would load API keys from .env
    return LLMClient(
        base_url="http://mock-llm-api.com",
        api_key="mock_key",
        model="gpt-4o",
    )

# Placeholder for Database initialization
def get_database() -> Database:
    # In a real app, this would connect to the SQLite file
    return Database()

async def run_console() -> None:
    print("--- LISA SYSTEM STARTUP ---")

    # 1. Initialize Infrastructure
    # Assuming a default timezone for the system
    time_provider = TimeProvider(timezone="Europe/Moscow")
    
    # 2. Initialize Persistence Layer
    # We need a connection object for the repository
    import sqlite3
    db_conn = sqlite3.connect("lisa_database.db")
    task_repo = TaskOutboxRepository()

    # 3. Initialize Core Layer 1 Components
    # Paths must match the actual file locations
    state_manager = StateManager(
        profiles_path="docs/BEHAVIORAL_PROFILES.md",
        rules_path="src/lisa/rules/rules.json",
        repo=task_repo
    )
    context_builder = ContextBuilder(time_provider=time_provider)

    # 4. Initialize Agents (Layer 1/2 interaction)
    llm_client = get_llm_client()
    
    # Mock prompts for agents
    energy_system_prompt = "You are an expert in human energy levels. Analyze the user message and current energy state to provide behavioral guidance."
    energy_agent = EnergyAgent(
        llm_client=llm_client,
        system_prompt=energy_system_prompt,
    )

    # 5. Initialize Memory (Layer 2)
    database = get_database()
    memory_manager = MemoryManager(
        db=database,
        allowed_categories={"fact", "preference", "emotion"}
    )

    print("\n--- SYSTEM READY ---")
    print("Enter 'exit' to quit.")

    while True:
        user_input = input("\nUser: ")
        if user_input.lower() == 'exit':
            break

        print("\n[Processing Message...]")
        
        # --- LAYER 1: STATE & CONTEXT ---
        # 1. Process message to trigger state changes (e.g., applying effects)
        state_manager.process_user_message(user_input)
        
        # 2. Build the comprehensive context for the LLM
        context = context_builder.get_context()
        print(f"Context built. Current Emotion Intensity: {context['current_state']['emotion_intensity']:.2f}")

        # --- LAYER 1/2: AGENT ANALYSIS ---
        # 3. Analyze state using agents (e.g., EnergyAgent)
        try:
            # Mock data for the agent analysis
            mock_energy_model = {"energy": {"scale": "linear"}}
            mock_energy_state = state_manager.get_current_state()
            
            agent_results = await energy_agent.analyze(
                user_message=user_input,
                energy_model=mock_energy_model,
                energy_state=mock_energy_state
            )
            print(f"Agent Analysis Complete. Guidance: {agent_results['behavioral_guidance'][0]}")

        except Exception as e:
            print(f"Agent Analysis Error: {e}")
            agent_results = {"behavioral_guidance": ["Default response"]}

        # --- LAYER 3: GENERATION (Mock) ---
        # In a full system, the LLM would now receive 'context' + 'agent_results'
        # and generate the final response.
        print("\n[LLM Response Mock]: Lisa processes the input based on her current state and agent guidance.")
        
        # --- LAYER 1: PERSISTENCE ---
        # 4. Save the final state after processing
        state_manager.save_state(db_conn)


def main() -> None:
    # This function is the entry point for the application
    try:
        import asyncio
        asyncio.run(run_console())
    except KeyboardInterrupt:
        print("\nSystem shutting down.")

if __name__ == "__main__":
    main()
