import os
import json
import uuid
import shutil
from datetime import datetime
from fastapi import FastAPI, Request, Form, Depends, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, Integer, String, Boolean, ForeignKey, Text, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
import uvicorn

# ==================== رمز مخفی ادمین ====================
SECRET_ADMIN_CODE = "123456" 

# ==================== تنظیمات دیتابیس ====================
DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL:
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    engine = create_engine(DATABASE_URL)
else:
    DATABASE_URL = "sqlite:///./quiz.db"
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

os.makedirs("uploads", exist_ok=True)
os.makedirs("templates", exist_ok=True)

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

# ==================== مدل‌های دیتابیس ====================
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True) # فقط نام
    # password_hash حذف شد
    # is_admin حذف شد (ادمین فقط با رمز مخفی وارد می‌شود)

class Quiz(Base):
    __tablename__ = "quizzes"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String)
    pdf_path = Column(String, nullable=True)
    questions = Column(Text)
    is_active = Column(Boolean, default=True)

class Result(Base):
    __tablename__ = "results"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    quiz_id = Column(Integer, ForeignKey("quizzes.id"))
    score = Column(Integer, default=0)
    total_correct = Column(Integer, default=0)
    total_wrong = Column(Integer, default=0)
    answers_json = Column(Text)
    is_approved = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.now)

Base.metadata.create_all(bind=engine)

# ==================== اپلیکیشن ====================
app = FastAPI()
templates = Jinja2Templates(directory="templates")
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")
sessions = {}

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={})

# ==================== ورود ساده (فقط با اسم) ====================
@app.post("/api/join")
async def join(name: str = Form(...), db=Depends(get_db)):
    # چک میکنیم اگر کاربری با این اسم قبلا بوده، همان را برگردان
    user = db.query(User).filter(User.username == name).first()
    if not user:
        user = User(username=name)
        db.add(user)
        db.commit()
        db.refresh(user)
    
    # یک توکن برای این کاربر می‌سازیم
    token = str(uuid.uuid4())
    sessions[token] = {"user_id": user.id, "username": user.username}
    return {"status": "ok", "token": token, "name": user.username, "user_id": user.id}

# ==================== مسیر مخفی ادمین ====================
@app.get("/secret-admin", response_class=HTMLResponse)
async def secret_admin_page(request: Request):
    return HTMLResponse("""
    <html dir="rtl"><body style="font-family:Tahoma; text-align:center; padding:50px;">
        <h2>ورود به پنل مدیریت</h2>
        <form action="/secret-admin" method="post">
            <input type="password" name="code" placeholder="رمز ادمین" style="padding:10px; font-size:16px;">
            <button type="submit" style="padding:10px 20px; font-size:16px; background:#3498db; color:white; border:none; cursor:pointer;">ورود</button>
        </form>
    </body></html>
    """)

@app.post("/secret-admin")
async def secret_admin_login(code: str = Form(...)):
    if code == SECRET_ADMIN_CODE:
        token = str(uuid.uuid4())
        sessions[token] = {"user_id": -1, "is_admin": True}
        return RedirectResponse(url=f"/admin?token={token}", status_code=303)
    return HTMLResponse("<h2 style='color:red; text-align:center;'>رمز اشتباه است!</h2>", status_code=401)

# ==================== API های آزمون ====================
@app.get("/api/quizzes")
async def get_quizzes(token: str, db=Depends(get_db)):
    if token not in sessions: raise HTTPException(status_code=401)
    quizzes = db.query(Quiz).filter(Quiz.is_active == True).all()
    return [{"id": q.id, "title": q.title, "has_pdf": bool(q.pdf_path)} for q in quizzes]

@app.get("/api/quiz/{quiz_id}")
async def get_quiz(quiz_id: int, token: str, db=Depends(get_db)):
    if token not in sessions: raise HTTPException(status_code=401)
    quiz = db.query(Quiz).get(quiz_id)
    q_data = json.loads(quiz.questions)
    safe_q = [{"id": q["id"], "text": q["text"], "options": q["options"]} for q in q_data]
    return {"title": quiz.title, "pdf_url": f"/uploads/{quiz.pdf_path}" if quiz.pdf_path else None, "questions": safe_q}

@app.post("/api/submit/{quiz_id}")
async def submit_quiz(quiz_id: int, token: str, answers_json: str = Form(...), db=Depends(get_db)):
    user_id = sessions[token]["user_id"]
    quiz = db.query(Quiz).get(quiz_id)
    correct_questions = json.loads(quiz.questions)
    user_answers = json.loads(answers_json)
    
    score, correct_count, wrong_count, details = 0, 0, 0, []
    for q in correct_questions:
        ans = user_answers.get(str(q["id"]), -1)
        is_correct = (ans == q["correct"])
        if is_correct: score += 10; correct_count += 1
        else: wrong_count += 1
        details.append({
            "question": q["text"], "user_answer": q["options"][ans] if ans != -1 else "بی‌پاسخ",
            "correct_answer": q["options"][q["correct"]], "is_correct": is_correct
        })
        
    db.add(Result(user_id=user_id, quiz_id=quiz_id, score=score, total_correct=correct_count, total_wrong=wrong_count, answers_json=json.dumps(details, ensure_ascii=False)))
    db.commit()
    return {"status": "ok", "score": score}

# ==================== API های ادمین ====================
@app.post("/api/admin/create_quiz")
async def create_quiz(title: str = Form(...), token: str = Form(...), questions_json: str = Form(...), pdf_file: UploadFile = File(None), db=Depends(get_db)):
    if token not in sessions or not sessions[token].get("is_admin"): raise HTTPException(status_code=403)
    pdf_filename = None
    if pdf_file and pdf_file.filename:
        pdf_filename = f"{uuid.uuid4()}_{pdf_file.filename}"
        with open(f"uploads/{pdf_filename}", "wb") as buffer:
            shutil.copyfileobj(pdf_file.file, buffer)
    db.add(Quiz(title=title, questions=questions_json, pdf_path=pdf_filename))
    db.commit()
    return {"status": "ok"}

@app.get("/api/admin/results")
async def get_all_results(token: str, db=Depends(get_db)):
    if token not in sessions or not sessions[token].get("is_admin"): raise HTTPException(status_code=403)
    results = db.query(Result).all()
    output = []
    for r in results:
        u = db.query(User).get(r.user_id)
        q = db.query(Quiz).get(r.quiz_id)
        output.append({
            "id": r.id, "username": u.username if u else "ناشناس", "quiz": q.title if q else "حذف شده", 
            "score": r.score, "correct": r.total_correct, "wrong": r.total_wrong, 
            "is_approved": r.is_approved, "details": json.loads(r.answers_json)
        })
    return output

@app.post("/api/admin/approve_result")
async def approve_result(result_id: int = Form(...), score: int = Form(...), token: str = Form(...), db=Depends(get_db)):
    if token not in sessions or not sessions[token].get("is_admin"): raise HTTPException(status_code=403)
    res = db.query(Result).get(result_id)
    if res: res.score = score; res.is_approved = True; db.commit()
    return {"status": "ok"}

@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin.html", context={})

@app.get("/player", response_class=HTMLResponse)
async def player_page(request: Request):
    return templates.TemplateResponse(request=request, name="player.html", context={})

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
