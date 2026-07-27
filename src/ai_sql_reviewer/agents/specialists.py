from ai_sql_reviewer.agents.base import SpecialistAgent


class PerformanceAgent(SpecialistAgent):
    prompt_name = "performance.txt"


class ArchitectureAgent(SpecialistAgent):
    prompt_name = "architecture.txt"


class CorrectnessAgent(SpecialistAgent):
    prompt_name = "correctness.txt"
