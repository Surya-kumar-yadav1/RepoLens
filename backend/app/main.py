from fastapi import FastAPI,HTTPException
from pydantic import BaseModel,Field
import asyncio
# Create FastAPI application
app = FastAPI(
    title="RepoLens API",
    description="AI-powered GitHub codebase assistant",
    version="0.1.0"
)
class Item(BaseModel):
    name:str=Field(...,min_length=3)
    age:int
    addr:str=None

# Health check endpoint
@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "ok",
        "service": "repolens-api"
    }
@app.post("/items/")
def read_item(item : Item):
    if item.age<=0:
        raise HTTPException(
            status_code=400,
            detail="Invalid Age!"
        )
    return {"Name:":item.name,"Age:":item.age,"Addr:":item.addr}

async def load_customer(cust_id:int):
    await asyncio.sleep(1)
    return "Surya"

async def load_age(cust_id:int):
    await asyncio.sleep(2)
    return 12
@app.get("/load_data/{cust_id}")
async def load_cust_data(cust_id:int):
    name=await load_customer(cust_id)
    age=await load_age(cust_id)
    return {name:age}
