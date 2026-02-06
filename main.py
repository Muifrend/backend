from fastapi import FastAPI, UploadFile, File, Form
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
import google.generativeai as genai
import shutil
import os
from pypdf import PdfReader 
from youdotcom import You
from dotenv import load_dotenv
import json
from datetime import datetime
from youdotcom.models import ContentsFormats

# --- 1. SETUP & CONFIG ---
load_dotenv()
DB_FILE = "db.json"

# Check keys immediately
if not os.getenv("GOOGLE_API_KEY"):
    print("⚠️ WARNING: GOOGLE_API_KEY is missing in .env")
if not os.getenv("YOU_API_KEY"):
    print("⚠️ WARNING: YOU_API_KEY is missing in .env")

genai.configure(api_key=os.getenv("GOOGLE_API_KEY"))

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"], 
    allow_headers=["*"], 
)

# --- 2. DATABASE HELPERS ---
def load_db():
    try:
        with open(DB_FILE, "r") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}

def save_to_db(data):
    with open(DB_FILE, "w") as f:
        json.dump(data, f, indent=4)

# --- 3. API ENDPOINTS ---

@app.post("/initialize-agent")
async def initialize_agent(
    job_title: str = Form(...),
    experience: str = Form(...),
    resume: UploadFile = File(...)
):
    print(f"\n🚀 Initializing Agent for: {job_title}")
    
    # Save PDF Locally
    file_location = f"temp_{resume.filename}"
    with open(file_location, "wb") as buffer:
        shutil.copyfileobj(resume.file, buffer)
        
    # Extract Text
    reader = PdfReader(file_location)
    resume_text = ""
    for page in reader.pages:
        resume_text += page.extract_text()
    
    # Create Profile String
    full_user_profile = f"""
    RESUME TEXT:
    {resume_text}
    
    USER NOTES:
    {experience}
    """
    
    # SAVE TO DB (Persistent Storage)
    db = load_db()
    db["USER_PROFILE"] = {
        "job_title": job_title,
        "profile_text": full_user_profile,
        "updated_at": str(datetime.now())
    }
    save_to_db(db)
    
    # Cleanup
    if os.path.exists(file_location):
        os.remove(file_location)
    
    return {"status": "success", "message": "Profile saved to database!"}


@app.post("/find-jobs")
def find_jobs(role: str):
    print(f"🔎 Searching for: {role}")
    
    # Handles both common variable names
    api_key = os.getenv("YOU_API_KEY") or os.getenv("YOUCOM_API_KEY")

    try:
        with You(api_key) as you:
            # Unified search for better relevance
            query = f"{role} intern application (site:greenhouse.io OR site:lever.co OR site:linkedin.com/jobs)"
            
            res = you.search.unified(query=query, count=10)
            
            jobs = []
            if res.results and res.results.web:
                for result in res.results.web:
                    jobs.append({
                        "title": result.title,
                        "company": result.title.split("-")[-1].strip() if "-" in result.title else "Unknown",
                        "url": result.url,
                        "snippet": getattr(result, 'description', 'Click for details')
                    })
            
            return {"status": "success", "jobs": jobs}

    except Exception as e:
        print(f"❌ SDK Error: {e}")
        return {"status": "error", "message": str(e)}


@app.post("/get-job-details")
def get_job_details(url: str):
    print(f"🕷️ Fetching details: {url}")
    
    # 1. Check Cache
    db = load_db()
    if url in db and "full_description" in db[url]:
        print(f"📂 Found in cache: {url}")
        return db[url]

    # 2. Fetch with You.com SDK
    api_key = os.getenv("YOU_API_KEY") or os.getenv("YOUCOM_API_KEY")
    
    try:
        with You(api_key) as you:
            res = you.contents.generate(
                urls=[url],
                formats=[ContentsFormats.MARKDOWN], 
            )

            full_text = ""
            for page in res:
                full_text = getattr(page, 'markdown', getattr(page, 'text', ''))

            if not full_text:
                full_text = "Content could not be fetched. Please read original link."

            # 3. Save to DB
            job_data = {
                "url": url,
                "full_description": full_text,
                "fetched_at": str(datetime.now()),
                "status": "Viewed"
            }
            
            db[url] = job_data
            save_to_db(db)

            return {"status": "success", **job_data}

    except Exception as e:
        print(f"❌ Error: {e}")
        return {"status": "error", "message": str(e)}


class CoverLetterRequest(BaseModel):
    url: str
    company_name: str
    role_title: str
    job_description: str

@app.post("/generate-cover-letter")
def generate_cover_letter(request: CoverLetterRequest):
    
    # 1. Load Profile from DB
    db = load_db()
    if "USER_PROFILE" not in db:
        return {"status": "error", "message": "❌ No resume found! Please initialize agent first."}
    
    user_profile = db["USER_PROFILE"]["profile_text"]

    print(f"✍️ Writing for {request.company_name}...")

    try:
        # 2. Generate with Gemini 2.5 Flash
        model = genai.GenerativeModel('gemini-2.5-flash')
        
        prompt = f"""
        You are an expert career coach. Write a compelling cover letter.
        
        ROLE: {request.role_title} at {request.company_name}
        
        JOB DESCRIPTION:
        {request.job_description}
        
        CANDIDATE PROFILE:
        {user_profile}
        
        INSTRUCTIONS:
        - Return ONLY the letter in Markdown format.
        - Do not use placeholders like [Your Name], use the real name from the profile.
        - Keep it under 250 words.
        """
        
        response = model.generate_content(prompt)
        letter = response.text

        # 3. Update DB Entry
        if request.url in db:
            db[request.url].update({
                "status": "Cover Letter Generated",
                "generated_cover_letter": letter,
                "applied_at": str(datetime.now())
            })
            save_to_db(db)

        return {"status": "success", "cover_letter": letter}

    except Exception as e:
        print(f"❌ Error: {e}")
        return {"status": "error", "message": str(e)}
    
