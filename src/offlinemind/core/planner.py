"""Multi-step Task Planner with discrete step states and dependencies."""

from __future__ import annotations
from dataclasses import dataclass, field
import enum
import json
import logging
import re
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)


class StepState(enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    REJECTED = "rejected"


class PlanCategory(enum.Enum):
    LEARNING = "learning"
    SOFTWARE_DEV = "software_dev"
    RESEARCH = "research"
    GENERAL = "general"


@dataclass
class PlanStep:
    step_id: int
    title: str
    description: str
    action_type: str = "generic" # 'tool', 'code', 'analysis', 'file', 'verification'
    tool_name: Optional[str] = None
    tool_args: Dict[str, Any] = field(default_factory=dict)
    state: StepState = StepState.PENDING
    result: Optional[Any] = None
    error: Optional[str] = None
    retries_left: int = 3

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "description": self.description,
            "action_type": self.action_type,
            "state": self.state.value,
            "result": str(self.result) if self.result is not None else None,
            "error": self.error,
        }


class TaskPlan:
    """Represents a coherent sequence of steps to accomplish a complex goal."""

    def __init__(
        self,
        goal: str,
        steps: Optional[List[PlanStep]] = None,
        category: PlanCategory = PlanCategory.GENERAL,
        is_executable: bool = True,
    ):
        self.goal = goal
        self.steps: List[PlanStep] = steps or []
        self.category: PlanCategory = category
        self.is_executable: bool = is_executable

    def add_step(self, title: str, description: str, action_type: str = "generic", tool_name: Optional[str] = None, tool_args: Optional[Dict[str, Any]] = None) -> PlanStep:
        step_id = len(self.steps) + 1
        step = PlanStep(
            step_id=step_id,
            title=title,
            description=description,
            action_type=action_type,
            tool_name=tool_name,
            tool_args=tool_args or {},
        )
        self.steps.append(step)
        return step

    def get_next_pending_step(self) -> Optional[PlanStep]:
        for step in self.steps:
            if step.state == StepState.PENDING:
                return step
        return None

    def is_complete(self) -> bool:
        return bool(self.steps) and all(s.state == StepState.COMPLETED for s in self.steps)

    def has_failed(self) -> bool:
        return any(s.state in {StepState.FAILED, StepState.REJECTED} for s in self.steps)

    def render_markdown(self) -> str:
        icons = {
            StepState.PENDING: "⏳",
            StepState.RUNNING: "🔄",
            StepState.COMPLETED: "✅",
            StepState.FAILED: "❌",
            StepState.BLOCKED: "🚫",
            StepState.REJECTED: "⛔",
        }
        if self.category == PlanCategory.LEARNING or not self.is_executable:
            lines = [
                f"### Study Plan: {self.goal}\n",
                "_Note: This is a structured learning/advisory plan. Study steps require your own practice and are not executed automatically by computer tools._\n",
            ]
        else:
            lines = [f"### Execution Plan: {self.goal}\n"]
        for s in self.steps:
            lines.append(f"{s.step_id}. {icons.get(s.state, '•')} **{s.title}** ({s.state.value}) - {s.description}")
        return "\n".join(lines)


class TaskPlanner:
    """Generates structured plans based on user goal."""

    _LEARNING_PATTERN = re.compile(
        r"\b(learn|study|master|curriculum|syllabus|roadmap|prepare\s+for|exam|course|tutorial|revise|revision)\b"
    )
    _RESEARCH_PATTERN = re.compile(
        r"\b(research|literature|survey|compare|comparison|investigate|summarize\s+sources)\b"
    )
    _SOFTWARE_PATTERN = re.compile(
        r"\b(csv|script|application|program|software|code|api|website|bot|debug|cli|tool|gui|app)\b"
    )
    _TOPIC_STOPWORDS = {
        "create", "make", "build", "write", "give", "me", "a", "an", "the", "plan",
        "study", "learning", "learn", "to", "for", "in", "on", "of", "and", "days",
        "day", "weeks", "week", "programming", "roadmap", "schedule", "curriculum",
    }

    @staticmethod
    def validate_goal(goal: str) -> Optional[str]:
        """Validates a task goal and returns an error message if invalid, else None."""
        cleaned = (goal or "").strip()
        if not cleaned:
            return "Task goal cannot be empty. Please describe the task to plan."
        if len(cleaned) < 3 or not any(ch.isalnum() for ch in cleaned):
            return "Task goal is too short or invalid. Please provide a clear goal."
        return None

    @classmethod
    def classify_goal(cls, goal: str) -> PlanCategory:
        """Classifies a user goal so learning goals do not misroute to software builds."""
        lower_g = (goal or "").strip().lower()
        # Learning intent takes precedence even when words like 'programming' appear.
        if cls._LEARNING_PATTERN.search(lower_g):
            return PlanCategory.LEARNING
        if cls._RESEARCH_PATTERN.search(lower_g) and not (
            "csv" in lower_g or "script" in lower_g or "application" in lower_g
        ):
            return PlanCategory.RESEARCH
        if cls._SOFTWARE_PATTERN.search(lower_g):
            return PlanCategory.SOFTWARE_DEV
        return PlanCategory.GENERAL

    @staticmethod
    def _extract_days(lower_g: str) -> Optional[int]:
        match = re.search(r"\b(\d+)\s*[-\s]?(?:day|days)\b", lower_g)
        if not match:
            return None
        try:
            days = int(match.group(1))
        except ValueError:
            return None
        if 1 <= days <= 30:
            return days
        return None

    @classmethod
    def _extract_learning_topic(cls, clean_goal: str) -> str:
        lower_g = clean_goal.lower()
        if "c++" in lower_g:
            return "C++"
        match = re.search(
            r"(?:learn|study|master|prepare\s+for)\s+(.+?)(?:\s+in\s+\d+\s*[-\s]?(?:day|days|week|weeks)|[.!?]*$)",
            clean_goal,
            re.IGNORECASE,
        )
        if match:
            candidate = match.group(1).strip(" .,:;!?")
            if candidate:
                return candidate
        for_match = re.search(
            r"(?:plan|roadmap|schedule|curriculum)\s+(?:for|on|to)\s+(.+?)(?:\s+in\s+\d+\s*[-\s]?(?:day|days)|[.!?]*$)",
            clean_goal,
            re.IGNORECASE,
        )
        if for_match:
            candidate = for_match.group(1).strip(" .,:;!?")
            if candidate:
                return candidate
        return clean_goal

    @classmethod
    def _goal_topic_keywords(cls, goal: str) -> List[str]:
        tokens = re.findall(r"[a-zA-Z0-9+#]+", goal.lower())
        return [t for t in tokens if len(t) >= 2 and not t.isdigit() and t not in cls._TOPIC_STOPWORDS]

    @classmethod
    def _try_llm_plan(
        cls,
        clean_goal: str,
        category: PlanCategory,
        llm_provider: Any,
        expected_days: Optional[int] = None,
    ) -> Optional[TaskPlan]:
        """Requests a concise structured plan from a live LLM provider and validates alignment."""
        if llm_provider is None or not hasattr(llm_provider, "generate"):
            return None
        try:
            if hasattr(llm_provider, "is_available") and not llm_provider.is_available():
                return None
        except Exception:
            return None

        day_hint = (
            f"Return exactly {expected_days} daily steps labeled 'Day 1: ...' through 'Day {expected_days}: ...'."
            if expected_days
            else "Return 4 to 7 clear, sequential steps."
        )
        prompt = (
            f"Create a concise structured {category.value} plan for this user goal:\n"
            f"Goal: {clean_goal}\n"
            f"{day_hint}\n"
            "Respond ONLY with a valid JSON array of objects, each having keys "
            "\"title\" and \"description\". Do not add markdown fences or extra commentary."
        )
        try:
            raw = llm_provider.generate(
                prompt,
                system_prompt="You are a structured planner that outputs valid JSON arrays only.",
                temperature=0.2,
                max_tokens=700,
            )
            if not raw or not isinstance(raw, str):
                return None
            start = raw.find("[")
            end = raw.rfind("]")
            if start == -1 or end <= start:
                return None
            parsed = json.loads(raw[start : end + 1])
            if not isinstance(parsed, list) or len(parsed) < 3:
                return None
            if expected_days and len(parsed) != expected_days:
                return None

            keywords = cls._goal_topic_keywords(clean_goal)
            combined_text = " ".join(
                f"{item.get('title', '')} {item.get('description', '')}"
                for item in parsed
                if isinstance(item, dict)
            ).lower()
            if keywords and not any(kw in combined_text for kw in keywords):
                return None

            is_exec = category != PlanCategory.LEARNING
            action_type = "study" if category == PlanCategory.LEARNING else "analysis"
            plan = TaskPlan(goal=clean_goal, category=category, is_executable=is_exec)
            for item in parsed:
                if not isinstance(item, dict):
                    return None
                title = str(item.get("title", "")).strip()
                desc = str(item.get("description", "")).strip()
                if not title or not desc:
                    return None
                plan.add_step(title, desc, action_type=action_type)
            return plan if plan.steps else None
        except Exception as exc:
            logger.debug("LLM planner fallback triggered for goal '%s': %s", clean_goal, exc)
            return None

    @classmethod
    def _build_learning_plan(cls, clean_goal: str, llm_provider: Optional[Any] = None) -> TaskPlan:
        lower_g = clean_goal.lower()
        days = cls._extract_days(lower_g)
        topic = cls._extract_learning_topic(clean_goal)

        if "c++" in lower_g and days == 7:
            plan = TaskPlan(goal=clean_goal, category=PlanCategory.LEARNING, is_executable=False)
            cpp_7_day = [
                ("Day 1: C++ introduction and syntax", "Install a compiler, write your first program, and learn variables, types, and basic I/O."),
                ("Day 2: Control flow and functions", "Practice if/else, switch statements, loops, and writing modular functions."),
                ("Day 3: Arrays, strings, and pointers", "Understand arrays, strings, references, pointers, and basic memory concepts."),
                ("Day 4: Object-oriented programming", "Learn classes, objects, constructors, encapsulation, inheritance, and polymorphism."),
                ("Day 5: STL and data structures", "Use Standard Template Library containers (vector, map, set) and basic algorithms."),
                ("Day 6: File handling and mini project", "Practice file I/O streams, error handling, and build a small console mini-project."),
                ("Day 7: Practice programs and revision", "Solve practice problems, debug common mistakes, and revise key C++ concepts."),
            ]
            for title, desc in cpp_7_day:
                plan.add_step(title, desc, action_type="study")
            return plan

        llm_plan = cls._try_llm_plan(clean_goal, PlanCategory.LEARNING, llm_provider, expected_days=days)
        if llm_plan is not None:
            return llm_plan

        plan = TaskPlan(goal=clean_goal, category=PlanCategory.LEARNING, is_executable=False)
        if days:
            stage_templates = [
                ("Introduction and setup", f"Set up tools/environment and learn core terminology for {topic}."),
                ("Fundamentals and syntax", f"Study foundational rules, building blocks, and core syntax of {topic}."),
                ("Control structures and core patterns", f"Practice core logic, structuring, and essential {topic} patterns."),
                ("Intermediate concepts", f"Explore deeper concepts, modular organization, and common workflows in {topic}."),
                ("Applied exercises", f"Work through guided examples and solve small problems using {topic}."),
                ("Mini project", f"Build a small practical mini-project applying {topic} end-to-end."),
                ("Practice and revision", f"Review weak areas, debug exercises, and consolidate {topic} knowledge."),
            ]
            for day_idx in range(1, days + 1):
                if day_idx == 1:
                    label, desc = stage_templates[0]
                elif day_idx == days:
                    label, desc = stage_templates[-1]
                else:
                    # Spread intermediate stages smoothly across Days 2..N-1
                    mid_pool = stage_templates[1:-1]
                    pos = int(((day_idx - 2) / max(1, days - 2)) * len(mid_pool))
                    pos = min(pos, len(mid_pool) - 1)
                    label, desc = mid_pool[pos]
                plan.add_step(f"Day {day_idx}: {topic} - {label}", desc, action_type="study")
            return plan

        general_study = [
            (f"{topic}: Fundamentals & Setup", f"Understand prerequisites, setup, and core overview of {topic}."),
            (f"{topic}: Core Concepts", f"Study the primary concepts and foundational building blocks of {topic}."),
            (f"{topic}: Guided Practice", f"Work through structured exercises and hands-on examples in {topic}."),
            (f"{topic}: Applied Mini-Project", f"Apply {topic} concepts in a small end-to-end practical project."),
            (f"{topic}: Revision & Assessment", f"Review notes, test understanding, and close remaining knowledge gaps."),
        ]
        for title, desc in general_study:
            plan.add_step(title, desc, action_type="study")
        return plan

    @classmethod
    def create_plan_for_goal(cls, goal: str, llm_provider: Optional[Any] = None) -> TaskPlan:
        """Decomposes a user goal into a structured multi-step plan aligned with goal type."""
        err = cls.validate_goal(goal)
        if err:
            raise ValueError(err)
        clean_goal = goal.strip()
        lower_g = clean_goal.lower()

        # CSV Data analysis workflow (preserve exact workflow steps)
        if "csv" in lower_g or ("data" in lower_g and ("graph" in lower_g or "chart" in lower_g or "analyze" in lower_g)):
            plan = TaskPlan(goal=clean_goal, category=PlanCategory.SOFTWARE_DEV, is_executable=True)
            plan.add_step("Find CSV", "Locate the target CSV dataset in the local workspace", action_type="file")
            plan.add_step("Inspect CSV", "Examine schema, header columns, and row counts", action_type="file")
            plan.add_step("Validate data", "Verify data types, null counts, and integrity", action_type="analysis")
            plan.add_step("Analyze data", "Calculate statistical summaries, aggregations, and metrics", action_type="analysis")
            plan.add_step("Generate graphs", "Generate data visualization code and render charts", action_type="code")
            plan.add_step("Save results", "Persist summary metrics and visualization artifacts to disk", action_type="file")
            plan.add_step("Test", "Execute validation test script on saved output", action_type="code")
            plan.add_step("Verify", "Verify accuracy, consistency, and completeness of results", action_type="verification")
            plan.add_step("Report", "Compile and present final summary report to the user", action_type="verification")
            return plan

        category = cls.classify_goal(clean_goal)
        if category == PlanCategory.LEARNING:
            return cls._build_learning_plan(clean_goal, llm_provider=llm_provider)

        llm_plan = cls._try_llm_plan(clean_goal, category, llm_provider)
        if llm_plan is not None:
            return llm_plan

        if category == PlanCategory.RESEARCH:
            plan = TaskPlan(goal=clean_goal, category=PlanCategory.RESEARCH, is_executable=True)
            plan.add_step("Clarify Research Scope", f"Define key questions and criteria for: '{clean_goal}'", action_type="analysis")
            plan.add_step("Gather Local Evidence", "Search local memory and indexed documents for relevant material", action_type="analysis")
            plan.add_step("Compare & Verify Sources", "Cross-check extracted points and identify missing evidence", action_type="verification")
            plan.add_step("Synthesize Findings", "Organize verified findings and gaps into a concise summary", action_type="verification")
            return plan

        if category == PlanCategory.SOFTWARE_DEV:
            plan = TaskPlan(goal=clean_goal, category=PlanCategory.SOFTWARE_DEV, is_executable=True)
            plan.add_step("Define Architecture", "Specify core components, inputs, outputs, and dependencies", action_type="analysis")
            plan.add_step("Generate Code", "Write modular implementation adhering to specifications", action_type="code")
            plan.add_step("Run Code", "Execute implementation in local Python runtime", action_type="tool")
            plan.add_step("Test & Verify", "Inspect return codes and assert functional correctness", action_type="verification")
            plan.add_step("Self-Correct", "Diagnose and fix any runtime exceptions or errors", action_type="code")
            plan.add_step("Final Report", "Summarize completed program and provide execution instructions", action_type="verification")
            return plan

        # Default general task plan
        plan = TaskPlan(goal=clean_goal, category=PlanCategory.GENERAL, is_executable=True)
        plan.add_step("Understand Requirements", f"Parse user objective: '{clean_goal}'", action_type="analysis")
        plan.add_step("Gather Context", "Retrieve relevant local knowledge, memory, or documents", action_type="analysis")
        plan.add_step("Execute Action", "Perform required computation or synthesize answer", action_type="generic")
        plan.add_step("Verify Response", "Verify factual grounding and absence of unsupported claims", action_type="verification")
        return plan
