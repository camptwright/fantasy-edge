"""Read-only current deployment documentation. No providers or task dispatch."""
import argparse
import asyncio
import json
from pathlib import Path


async def main(args):
    from src.db.client import get_worker_db
    from src.services.current_state import collect,markdown
    async with get_worker_db() as db:
        report=await collect(db,deployment_host=args.deployment_host)
    content=markdown(report) if args.format=='markdown' else json.dumps(report,indent=2,default=str)+'\n'
    if args.output:Path(args.output).write_text(content)
    else:print(content,end='')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment-host',required=True,help='Explicit observed deployment host; never inferred from stale docs.')
    parser.add_argument('--format',choices=('json','markdown'),default='markdown')
    parser.add_argument('--output',help='Optional explicit destination; defaults to stdout.')
    asyncio.run(main(parser.parse_args()))
