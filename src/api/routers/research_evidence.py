"""Private read-only research status, mounted with application authentication."""
from fastapi import APIRouter, Response
from src.services.research_evidence_status import read

router = APIRouter(prefix='/api/v2/fantasy', tags=['research-evidence'])


@router.get('/research-evidence')
def research_evidence(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return read()
