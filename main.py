from fastapi import FastAPI, UploadFile, File, Form
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
import google.generativeai as genai
import shutil
import os
from pypdf import PdfReader # To read the resume
import requests
from youdotcom import You
from bs4 import BeautifulSoup
from dotenv import load_dotenv
import json
from datetime import datetime
from youdotcom.models import ContentsFormats

DB_FILE = "db.json"

def load_db():
    try:
        with open(DB_FILE, "r") as f:
            return json.load(f)
    except FileNotFoundError:
        return {} # Return empty dict if file doesn't exist

def save_to_db(data):
    with open(DB_FILE, "w") as f:
        json.dump(data, f, indent=4)
load_dotenv()

genai.configure(api_key=os.getenv("GOOGLE_API_KEY"))

app = FastAPI()

# Store user data temporarily (or use a DB in a real app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allows ALL origins (Perfect for Hackathons)
    allow_credentials=True,
    allow_methods=["*"],  # Allows all methods (POST, GET, etc.)
    allow_headers=["*"],  # Allows all headers
)

CURRENT_USER_CONTEXT = {}

@app.post("/initialize-agent")
async def initialize_agent(
    job_title: str = Form(...),
    experience: str = Form(...),
    resume: UploadFile = File(...)
):
    print("\n" + "="*30)
    print("🚀 DATA RECEIVED FROM FRONTEND!")
    print(f"📌 Job Title: {job_title}")
    print(f"📌 User Notes: {experience}")
    print(f"📌 Resume Filename: {resume.filename}")
    print(f"📌 Resume Size: {resume.size} bytes") # If 0, the file is empty
    print("="*30 + "\n")
    """
    Step 1: Receive the User's Job Goal and CV.
    Step 2: Extract text from the CV so DeepMind can read it.
    """
    
    # 1. SAVE THE PDF LOCALLY
    file_location = f"temp_{resume.filename}"
    with open(file_location, "wb") as buffer:
        shutil.copyfileobj(resume.file, buffer)
        
    # 2. EXTRACT TEXT FROM PDF (So DeepMind can read it)
    reader = PdfReader(file_location)
    resume_text = ""
    for page in reader.pages:
        resume_text += page.extract_text()
    
    # 3. SAVE CONTEXT TO MEMORY
    # We combine the Resume + The "Additional Experience" into one text block
    full_user_profile = f"""
    RESUME:
    {resume_text}
    
    ADDITIONAL USER CONTEXT:
    {experience}
    """
    
    # Save to a global variable or file to use later in the "Apply" step
    CURRENT_USER_CONTEXT["job_title"] = job_title
    CURRENT_USER_CONTEXT["profile"] = full_user_profile
    
    # Clean up the file
    os.remove(file_location)
    
    print(f"Agent initialized for role: {job_title}")
    
    return {
        "status": "success", 
        "message": "Profile loaded. I am ready to hunt.",
        "extracted_resume_length": len(resume_text)
    }


@app.post("/find-jobs")
def find_jobs(role: str):
    print(f"🔎 Searching for: {role}")

    # Use your environment variable or hardcode for the hackathon
    api_key = os.getenv("YOUCOM_API_KEY")
    # api_key = "your-actual-key-here"

    if not api_key:
        return {"status": "error", "message": "Missing API Key"}

    try:
        # Initialize the SDK
        with You(api_key) as you:
            
            # Use the "Unified" search which is smarter
            # We add "application" to the query to find actionable pages
            query = f"{role} intern application (site:greenhouse.io OR site:lever.co OR site:linkedin.com/jobs)"
            
            print(f"🚀 Sending Query: {query}")
            
            # The SDK handles the request and parsing automatically
            res = you.search.unified(
                query=query,
                count=10
            )

            jobs = []
            
            # Check if we got web results
            if res.results and res.results.web:
                for result in res.results.web:
                    # Map the SDK object to your frontend's expected format
                    jobs.append({
                        "title": result.title,
                        "company": extract_company(result.title),
                        "url": result.url,
                        # safely get description or empty string
                        "snippet": getattr(result, 'description', 'No description available')
                    })
            
            print(f"✅ Found {len(jobs)} jobs")
            return {"status": "success", "jobs": jobs}

    except Exception as e:
        print(f"❌ SDK Error: {e}")
        return {"status": "error", "message": str(e)}

# (Keep your extract_company helper function at the bottom)
def extract_company(title):
    if "-" in title:
        return title.split("-")[-1].strip()
    return "Unknown"

@app.post("/get-job-details")
def get_job_details(url: str):
    """
    Visits the job URL and scrapes the full description.
    Works best on Greenhouse, Lever, and Workday.
    """
    print(f"🕷️ Scraping full text from: {url}")
    db = load_db()
    if url in db and "full_description" in db[url]:
        print(f"📂 Found in cache: {url}")
        return db[url] # Return saved data immediately!
    

        # 1. Fetch the page HTML
    print(f"🕷️ SDK Fetching FULL content: {url}")
    api_key = os.getenv("YOUCOM_API_KEY") 
    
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
                full_text = "No content found."

            # 2. SAVE TO LOCAL DB
            job_data = {
                "url": url,
                "full_description": full_text,
                "fetched_at": str(datetime.now()),
                "status": "Viewed" # Mark it as viewed in your tracker
            }
            
            # Update the specific URL key
            db[url] = job_data
            save_to_db(db)
            print("💾 Saved to db.json")

            return {"status": "success", **job_data}

    except Exception as e:
        print(f"❌ Error: {e}")
        return {"status": "error", "message": str(e)}



class CoverLetterRequest(BaseModel):
    job_description: str
    user_resume: str
    company_name: str
    role_title: str
    
@app.post("/generate-cover-letter")
def generate_cover_letter(request: CoverLetterRequest):
    print(f"✍️ Asking Gemini to write for {request.company_name}...")

    # 1. Select the Model (Flash is fast/free, Pro is smarter)
    model = genai.GenerativeModel('gemini-1.5-flash')

    # 2. Construct the Prompt
    prompt = f"""
    You are an expert career coach. Write a compelling cover letter.
    
    JOB TITLE: {request.role_title}
    COMPANY: {request.company_name}
    
    JOB DESCRIPTION:
    {request.job_description}
    
    MY RESUME:
    {request.user_resume}
    
    INSTRUCTIONS:
    - Don't use placeholders like [Your Name]. Use the name from the resume.
    - Keep it professional but energetic.
    - Explicitly mention 2 skills from the resume that match the job description.
    - Return the output in clean Markdown format.
    """

    try:
        # 3. Generate Content
        response = model.generate_content(prompt)
        
        # 4. Extract Text
        letter = response.text
        
        return {"status": "success", "cover_letter": letter}

    except Exception as e:
        print(f"❌ Gemini Error: {e}")
        return {"status": "error", "message": str(e)}