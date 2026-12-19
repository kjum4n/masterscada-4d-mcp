"""One local stdio client for CLI tools and reproducible tests."""
from contextlib import asynccontextmanager
from pathlib import Path
import json,os,sys
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

here=Path(__file__).resolve().parent
entry=here.parents[1]/'outputs'/'masterscada_mcp.py'


@asynccontextmanager
async def connect(profile=None):
    params=StdioServerParameters(command=sys.executable,args=[str(entry)]+([] if profile is None else ['--profile',profile]),env={**os.environ,'PYTHONIOENCODING':'utf-8'})
    async with stdio_client(params) as (r,w):
        async with ClientSession(r,w) as session:
            await session.initialize()
            async def call(tool,*,error=None,**args):
                result=await session.call_tool(tool,args)
                value=result.content[0].text
                if error is not None:
                    if not result.is_error or error not in value:
                        raise RuntimeError(f'{tool}: expected {error}, got {value[:320]}')
                    return value
                if result.is_error:
                    raise RuntimeError(value)
                return json.loads(value)
            yield session,call
