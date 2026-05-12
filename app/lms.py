"""LMS adapter boundary plus a seeded mock implementation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class LMSCourse:
    course_id: str
    title: str
    subject: str
    grade_band: str


@dataclass(frozen=True)
class LMSStudent:
    student_id: str
    display_name: str


@dataclass(frozen=True)
class LMSMaterial:
    material_id: str
    skill_id: str
    title: str
    snippet: str
    source: str


@dataclass(frozen=True)
class LMSPracticeItem:
    item_id: str
    skill_id: str
    prompt: str
    expected_answer: str


@dataclass(frozen=True)
class LMSSkill:
    skill_id: str
    title: str


@dataclass(frozen=True)
class LMSSkillEdge:
    skill_id: str
    prereq_skill_id: str


class LMSAdapter(Protocol):
    def list_courses(self) -> list[LMSCourse]: ...

    def list_roster(self, course_id: str) -> list[LMSStudent]: ...

    def get_skills(self, course_id: str) -> list[LMSSkill]: ...

    def get_skill_graph(self, course_id: str) -> list[LMSSkillEdge]: ...

    def get_course_materials(self, course_id: str) -> list[LMSMaterial]: ...

    def get_practice_items(self, course_id: str) -> list[LMSPracticeItem]: ...

    def create_assignment_draft(self, course_id: str, title: str, body: str) -> dict: ...

    def write_gradebook_entry(
        self, course_id: str, student_id: str, score: float,
    ) -> dict: ...


class MockLMSAdapter:
    """Single-class mock for the grade 6 fractions pilot.

    Models a five-skill prerequisite chain:

        basic_concept ── equivalent ── lcd ── add_unlike ── subtract_unlike
                       └─ add_like

    Two materials and two practice items per skill so the adaptive
    selector has real choices.
    """

    _COURSE = LMSCourse(
        course_id="math6-fractions",
        title="Grade 6 Math - Fractions",
        subject="math",
        grade_band="6",
    )

    _ROSTER = [
        LMSStudent(student_id="s1", display_name="Avery Chen"),
        LMSStudent(student_id="s2", display_name="Jordan Lee"),
        LMSStudent(student_id="s3", display_name="Maya Patel"),
    ]

    _SKILLS = [
        LMSSkill(skill_id="fractions.basic_concept", title="Fraction basics"),
        LMSSkill(skill_id="fractions.equivalent", title="Equivalent fractions"),
        LMSSkill(skill_id="fractions.lcd", title="Least common denominator"),
        LMSSkill(
            skill_id="fractions.add_like_denominators",
            title="Add fractions with like denominators",
        ),
        LMSSkill(
            skill_id="fractions.add_unlike_denominators",
            title="Add fractions with unlike denominators",
        ),
        LMSSkill(
            skill_id="fractions.subtract_unlike_denominators",
            title="Subtract fractions with unlike denominators",
        ),
    ]

    _SKILL_EDGES = [
        LMSSkillEdge(
            skill_id="fractions.equivalent",
            prereq_skill_id="fractions.basic_concept",
        ),
        LMSSkillEdge(
            skill_id="fractions.lcd",
            prereq_skill_id="fractions.equivalent",
        ),
        LMSSkillEdge(
            skill_id="fractions.add_like_denominators",
            prereq_skill_id="fractions.basic_concept",
        ),
        LMSSkillEdge(
            skill_id="fractions.add_unlike_denominators",
            prereq_skill_id="fractions.equivalent",
        ),
        LMSSkillEdge(
            skill_id="fractions.add_unlike_denominators",
            prereq_skill_id="fractions.lcd",
        ),
        LMSSkillEdge(
            skill_id="fractions.subtract_unlike_denominators",
            prereq_skill_id="fractions.add_unlike_denominators",
        ),
    ]

    _MATERIALS = [
        # basic_concept
        LMSMaterial(
            material_id="mat-fractions-basic-1",
            skill_id="fractions.basic_concept",
            title="What is a fraction?",
            snippet="A fraction a/b represents a parts of b equal parts of a whole.",
            source="course:math6/unit3/lesson0",
        ),
        LMSMaterial(
            material_id="mat-fractions-basic-2",
            skill_id="fractions.basic_concept",
            title="Reading and writing fractions",
            snippet="Write 'three out of four equal parts' as 3/4.",
            source="course:math6/unit3/lesson0#read",
        ),
        # equivalent
        LMSMaterial(
            material_id="mat-fractions-equiv-1",
            skill_id="fractions.equivalent",
            title="Equivalent fractions",
            snippet="Multiply numerator and denominator by the same nonzero number to get an equivalent fraction.",
            source="course:math6/unit3/lesson1",
        ),
        LMSMaterial(
            material_id="mat-fractions-equiv-2",
            skill_id="fractions.equivalent",
            title="Worked example: 1/2 = 3/6",
            snippet="Multiply 1/2 by 3/3 to get 3/6.",
            source="course:math6/unit3/lesson1#example",
        ),
        # lcd
        LMSMaterial(
            material_id="mat-fractions-lcd-1",
            skill_id="fractions.lcd",
            title="Finding the least common denominator",
            snippet="The LCD of two fractions is the LCM of their denominators.",
            source="course:math6/unit3/lesson1b",
        ),
        LMSMaterial(
            material_id="mat-fractions-lcd-2",
            skill_id="fractions.lcd",
            title="Worked example: LCD of 1/4 and 1/6 is 12",
            snippet="LCM(4, 6) = 12. Use 12 as the common denominator.",
            source="course:math6/unit3/lesson1b#example",
        ),
        # add_like_denominators
        LMSMaterial(
            material_id="mat-fractions-add-like-1",
            skill_id="fractions.add_like_denominators",
            title="Adding fractions with like denominators",
            snippet="Add the numerators; keep the denominator. Reduce if possible.",
            source="course:math6/unit3/lesson1a",
        ),
        LMSMaterial(
            material_id="mat-fractions-add-like-2",
            skill_id="fractions.add_like_denominators",
            title="Worked example: 1/5 + 2/5 = 3/5",
            snippet="1/5 + 2/5 = (1+2)/5 = 3/5.",
            source="course:math6/unit3/lesson1a#example",
        ),
        # add_unlike_denominators (pre-existing pilot skill)
        LMSMaterial(
            material_id="mat-fractions-unlike-1",
            skill_id="fractions.add_unlike_denominators",
            title="Adding fractions with unlike denominators",
            snippet="Find the LCD, convert each fraction, then add the numerators.",
            source="course:math6/unit3/lesson2",
        ),
        LMSMaterial(
            material_id="mat-fractions-unlike-2",
            skill_id="fractions.add_unlike_denominators",
            title="Worked example: 1/3 + 1/4",
            snippet="LCD is 12. 1/3 = 4/12, 1/4 = 3/12. Sum = 7/12.",
            source="course:math6/unit3/lesson2#example",
        ),
        # subtract_unlike_denominators
        LMSMaterial(
            material_id="mat-fractions-sub-unlike-1",
            skill_id="fractions.subtract_unlike_denominators",
            title="Subtracting fractions with unlike denominators",
            snippet="Find the LCD, convert each fraction, then subtract the numerators.",
            source="course:math6/unit3/lesson3",
        ),
        LMSMaterial(
            material_id="mat-fractions-sub-unlike-2",
            skill_id="fractions.subtract_unlike_denominators",
            title="Worked example: 3/4 - 1/3",
            snippet="LCD is 12. 3/4 = 9/12, 1/3 = 4/12. Difference = 5/12.",
            source="course:math6/unit3/lesson3#example",
        ),
    ]

    _ITEMS = [
        # basic_concept — answers expressed as fractions so the deterministic
        # scorer (which uses fractions.Fraction) works without bespoke parsing.
        LMSPracticeItem(
            item_id="pi-fractions-basic-1",
            skill_id="fractions.basic_concept",
            prompt="Express 'three out of four equal parts' as a fraction.",
            expected_answer="3/4",
        ),
        LMSPracticeItem(
            item_id="pi-fractions-basic-2",
            skill_id="fractions.basic_concept",
            prompt="Express 'five out of eight equal parts' as a fraction.",
            expected_answer="5/8",
        ),
        # equivalent
        LMSPracticeItem(
            item_id="pi-fractions-equiv-1",
            skill_id="fractions.equivalent",
            prompt="Write a fraction equivalent to 1/2 with denominator 6.",
            expected_answer="3/6",
        ),
        LMSPracticeItem(
            item_id="pi-fractions-equiv-2",
            skill_id="fractions.equivalent",
            prompt="Write a fraction equivalent to 2/3 with denominator 9.",
            expected_answer="6/9",
        ),
        # lcd
        LMSPracticeItem(
            item_id="pi-fractions-lcd-1",
            skill_id="fractions.lcd",
            prompt="What is the least common denominator of 1/4 and 1/6?",
            expected_answer="12",
        ),
        LMSPracticeItem(
            item_id="pi-fractions-lcd-2",
            skill_id="fractions.lcd",
            prompt="What is the least common denominator of 1/3 and 1/5?",
            expected_answer="15",
        ),
        # add_like_denominators
        LMSPracticeItem(
            item_id="pi-fractions-add-like-1",
            skill_id="fractions.add_like_denominators",
            prompt="Compute 1/5 + 2/5.",
            expected_answer="3/5",
        ),
        LMSPracticeItem(
            item_id="pi-fractions-add-like-2",
            skill_id="fractions.add_like_denominators",
            prompt="Compute 3/8 + 1/8.",
            expected_answer="4/8",
        ),
        # add_unlike_denominators (pre-existing)
        LMSPracticeItem(
            item_id="pi-fractions-unlike-1",
            skill_id="fractions.add_unlike_denominators",
            prompt="Compute 1/3 + 1/4.",
            expected_answer="7/12",
        ),
        LMSPracticeItem(
            item_id="pi-fractions-unlike-2",
            skill_id="fractions.add_unlike_denominators",
            prompt="Compute 2/5 + 1/10.",
            expected_answer="1/2",
        ),
        # subtract_unlike_denominators
        LMSPracticeItem(
            item_id="pi-fractions-sub-unlike-1",
            skill_id="fractions.subtract_unlike_denominators",
            prompt="Compute 3/4 - 1/3.",
            expected_answer="5/12",
        ),
        LMSPracticeItem(
            item_id="pi-fractions-sub-unlike-2",
            skill_id="fractions.subtract_unlike_denominators",
            prompt="Compute 1/2 - 1/3.",
            expected_answer="1/6",
        ),
    ]

    def list_courses(self) -> list[LMSCourse]:
        return [self._COURSE]

    def list_roster(self, course_id: str) -> list[LMSStudent]:
        return list(self._ROSTER) if course_id == self._COURSE.course_id else []

    def get_skills(self, course_id: str) -> list[LMSSkill]:
        return list(self._SKILLS) if course_id == self._COURSE.course_id else []

    def get_skill_graph(self, course_id: str) -> list[LMSSkillEdge]:
        return list(self._SKILL_EDGES) if course_id == self._COURSE.course_id else []

    def get_course_materials(self, course_id: str) -> list[LMSMaterial]:
        return list(self._MATERIALS) if course_id == self._COURSE.course_id else []

    def get_practice_items(self, course_id: str) -> list[LMSPracticeItem]:
        return list(self._ITEMS) if course_id == self._COURSE.course_id else []

    def create_assignment_draft(self, course_id: str, title: str, body: str) -> dict:
        return {"course_id": course_id, "title": title, "body": body, "draft": True}

    def write_gradebook_entry(
        self, course_id: str, student_id: str, score: float,
    ) -> dict:
        return {
            "course_id": course_id,
            "student_id": student_id,
            "score": score,
            "written": True,
        }
