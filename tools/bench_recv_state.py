import asyncio, os, sys, time, json
os.environ.setdefault("DATABASE_URL","postgresql+asyncpg://x:y@127.0.0.1:1/z"); os.environ.setdefault("JWT_SECRET","x")
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","backend","app"))
import redis.asyncio as aioredis, orjson
from session_manager import TradingSessionManager
U,H=7,"hub"
N=int(sys.argv[1]) if len(sys.argv)>1 else 20000
BATCH=int(sys.argv[2]) if len(sys.argv)>2 else 500
async def main():
    rc=aioredis.from_url("redis://127.0.0.1:6390/1",decode_responses=True); await rc.flushdb()
    sm=TradingSessionManager(rc); sm._start_counter_cache[f"{U}_{H}"]=0
    ids=[f"{i:016d}" for i in range(1,N+1)]
    for i in range(0,N,2000):
        await sm.store_orders_batch(U,H,[{"order_id":x,"order_data":"RAW"+x,"message_type":"0001"} for x in ids[i:i+2000]])
    # 3 responses/order: accept + 2 fills
    resps=[]
    for x in ids:
        resps += [(x,x+"0172"+" "*40,"0172"),(x,x+"0105"+" "*40,"0105"),(x,x+"0105"+" "*40,"0105")]
    t=time.perf_counter(); c0=time.process_time(); out_all=[]
    for i in range(0,len(resps),BATCH):
        out_all+=await sm.process_responses_batch(U,H,resps[i:i+BATCH])
    dt=time.perf_counter()-t; cpu=time.process_time()-c0
    print(f"redis state machine: {len(resps)/dt:,.0f} resp/s  wall={dt:.2f}s  python_cpu={cpu:.2f}s ({cpu/len(resps)*1e6:.1f} us/resp)")
    # websocket serialization
    t=time.perf_counter()
    for i in range(0,len(out_all),BATCH):
        orjson.dumps([{"type":"order_response","order_id":o[0],"data":o[1],"message_type":o[2]} for o in out_all[i:i+BATCH]])
    dt=time.perf_counter()-t
    print(f"orjson WS serialize: {len(out_all)/dt:,.0f} resp/s ({dt/len(out_all)*1e6:.1f} us/resp)")
asyncio.run(main())
