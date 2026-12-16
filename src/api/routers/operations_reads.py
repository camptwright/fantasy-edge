"""Authenticated operational reads shared by production and preview."""
from fastapi import APIRouter, Depends, Response
from src.db.client import get_db

router=APIRouter()


@router.get('/api/v2/operations/usefulness')
async def usefulness(response:Response,db=Depends(get_db)):
    from src.services.useful_data_status import collect
    response.headers['Cache-Control']='no-store'
    return await collect(db)


@router.get('/metrics')
async def metrics(db=Depends(get_db)):
    from src.services.useful_data_status import collect,prometheus
    return Response(prometheus(await collect(db)),media_type='text/plain; version=0.0.4',
                    headers={'Cache-Control':'no-store'})
