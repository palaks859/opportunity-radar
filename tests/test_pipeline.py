from src.llm.budget import BudgetExceededError
from src.pipeline.extractor import ExtractedPosting, _strip_json_fences
from src.pipeline.matcher import check_requirements, verify_resume_skills
from src.scrapers.base import compute_content_hash


def test_hash():
    assert compute_content_hash("https://a.com", "Python  FastAPI") == compute_content_hash(" https://a.com ", "python fastapi")


def test_verify_skills():
    res = {"skills": ["Python", "Docker"], "projects": ["FastAPI backend"]}
    assert verify_resume_skills(["Python", "Docker", "FastAPI", "Ruby"], res) == ["Python", "Docker", "FastAPI"]


def test_check_reqs():
    out = check_requirements(["Python", "UnknownSkillXYZ"])
    assert "Python" in out["verified_matched_skills"]
    assert "UnknownSkillXYZ" in out["missing_skills"]


def test_schema():
    payload = '{"title": "AI Intern", "company": "Pristine", "skills": ["Python"]}'
    p = ExtractedPosting.model_validate_json(_strip_json_fences(payload))
    assert p.title == "AI Intern"
    assert p.company == "Pristine"


def test_budget_err():
    assert isinstance(BudgetExceededError("cap"), RuntimeError)
