from datetime import datetime,timezone
import httpx
import pytest
from src.services.nba_availability import public_report


@pytest.mark.asyncio
async def test_denied_index_uses_bounded_public_dated_reports():
    calls=[]
    async def fetch(url):
        calls.append(url)
        status=403 if url=='index' else 404 if len(calls)==2 else 200
        response=httpx.Response(status,request=httpx.Request('GET',url if url!='index' else 'https://official.nba.com/'))
        response.raise_for_status()
        return b'%PDF-test'
    reported,source,pdf=await public_report(fetch,'index',datetime(2026,10,28,21,59,tzinfo=timezone.utc))
    assert source.endswith('2026-10-28_05_30PM.pdf')
    assert len(calls)==3 and pdf.startswith(b'%PDF-')
    assert reported<datetime(2026,10,28,21,59,tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_denied_pdf_is_not_retried():
    calls=[]
    async def fetch(url):
        calls.append(url)
        response=httpx.Response(403,request=httpx.Request('GET','https://official.nba.com/'))
        response.raise_for_status()
    with pytest.raises(httpx.HTTPStatusError):
        await public_report(fetch,'index',datetime.now(timezone.utc))
    assert len(calls)==2


@pytest.mark.asyncio
async def test_missing_public_reports_stop_after_five_attempts():
    calls=[]
    async def fetch(url):
        calls.append(url)
        response=httpx.Response(403 if url=='index' else 404,request=httpx.Request('GET','https://official.nba.com/'))
        response.raise_for_status()
    assert await public_report(fetch,'index',datetime.now(timezone.utc)) is None
    assert len(calls)==6
