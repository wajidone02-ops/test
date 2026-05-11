from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from supabase import create_client
import httpx
import os
from dotenv import load_dotenv

load_dotenv()

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

RUNPOD_API_KEY = os.getenv("RUNPOD_API_KEY")
RUNPOD_ENDPOINT_ID = os.getenv("RUNPOD_ENDPOINT_ID")
RUNPOD_URL = f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}/runsync"
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

class TTSRequest(BaseModel):
    text: str
    voice: str = "af_bella"
    speed: float = 1.0

class RegisterRequest(BaseModel):
    email: str
    password: str

# Helper — token se user nikalo
async def get_current_user(authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="Token nahi diya!")
    
    token = authorization.replace("Bearer ", "").strip()
    
    try:
        user = supabase.auth.get_user(token)
        if not user or not user.user:
            raise HTTPException(status_code=401, detail="Token invalid!")
        return user.user
    except HTTPException:
        raise
    except Exception as e:
        print(f"Auth error: {e}")
        # Token se directly user ID nikalo
        try:
            response = supabase.auth.get_user(token)
            return response.user
        except:
            raise HTTPException(status_code=401, detail="Token invalid ya expire ho gaya!")

# Health check
@app.get("/")
def root():
    return {"status": "VoiceForge API running ✅"}

# Register
@app.post("/auth/register")
async def register(req: RegisterRequest):
    try:
        res = supabase.auth.sign_up({
            "email": req.email,
            "password": req.password
        })
        user_id = res.user.id

        # Credits table mein add karo
        supabase.table("user_credits").insert({
            "user_id": user_id,
            "credits": 5000,
            "plan": "free"
        }).execute()

        return {"status": "success", "message": "Account ban gaya!"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

# Login
@app.post("/auth/login")
async def login(req: RegisterRequest):
    try:
        res = supabase.auth.sign_in_with_password({
            "email": req.email,
            "password": req.password
        })
        return {
            "status": "success",
            "access_token": res.session.access_token,
            "user_id": res.user.id
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

# Credits check
@app.get("/credits")
async def get_credits(user=Depends(get_current_user)):
    try:
        res = supabase.table("user_credits")\
            .select("*")\
            .eq("user_id", user.id)\
            .single()\
            .execute()
        return {
            "credits": res.data["credits"],
            "plan": res.data["plan"]
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

# TTS Generate
@app.post("/generate")
async def generate_audio(request: TTSRequest, user=Depends(get_current_user)):

    if not request.text.strip():
        raise HTTPException(status_code=400, detail="Text empty hai!")

    if len(request.text) > 5000:
        raise HTTPException(status_code=400, detail="5000 chars se zyada nahi!")

    # Credits check karo
    credits_res = supabase.table("user_credits")\
        .select("credits")\
        .eq("user_id", user.id)\
        .single()\
        .execute()

    current_credits = credits_res.data["credits"]
    chars_needed = len(request.text)

    if current_credits < chars_needed:
        raise HTTPException(status_code=402, detail="Credits khatam! Upgrade karo.")

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                RUNPOD_URL,
                headers={
                    "Authorization": f"Bearer {RUNPOD_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "input": {
                        "text": request.text,
                        "voice": request.voice,
                        "speed": request.speed
                    }
                }
            )

        data = response.json()

        if data.get("status") == "COMPLETED":
            audio_base64 = data["output"]["audio_base64"]

            # Credits katao
            supabase.table("user_credits")\
                .update({"credits": current_credits - chars_needed})\
                .eq("user_id", user.id)\
                .execute()

            # History save karo
            supabase.table("generations").insert({
                "user_id": user.id,
                "text": request.text,
                "voice": request.voice,
                "model": "studio",
                "chars_used": chars_needed
            }).execute()

            return {
                "status": "success",
                "audio_base64": audio_base64,
                "chars_used": chars_needed,
                "credits_remaining": current_credits - chars_needed
            }
        else:
            raise HTTPException(status_code=500, detail="RunPod error: " + str(data))

    except Exception as e:
        print(f"ERROR: {e}")
        raise HTTPException(status_code=500, detail=str(e))