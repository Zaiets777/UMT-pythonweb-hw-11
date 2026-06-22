import os
import cloudinary
import cloudinary.uploader
from fastapi import FastAPI, Depends, HTTPException, status, UploadFile, File, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from database import SessionLocal, engine, get_db
import models, schemas, crud, auth, email_service

models.Base.metadata.create_all(bind=engine)

limiter = Limiter(key_func=get_remote_address)
app = FastAPI(title="Contacts API Secure")
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Cloudinary Config
cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET")
)

# ---- AUTH & USERS ----
@app.post("/register", response_model=schemas.UserResponse, status_code=201)
async def register(user: schemas.UserCreate, db: Session = Depends(get_db)):
    if crud.get_user_by_email(db, email=user.email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    
    hashed_password = auth.get_password_hash(user.password)
    new_user = crud.create_user(db=db, user=user, hashed_password=hashed_password)
    
    # Відправка email (верифікація)
    verification_token = auth.create_access_token(data={"sub": new_user.email})
    try:
        await email_service.send_verification_email(new_user.email, verification_token)
    except Exception as e:
        print(f"Помилка відправки листа (швидше за все фейкові дані в .env): {e}")
    
    return new_user

@app.post("/login", response_model=schemas.Token)
def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = crud.get_user_by_email(db, email=form_data.username)
    if not user or not auth.verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    
    access_token = auth.create_access_token(data={"sub": user.email})
    return {"access_token": access_token, "token_type": "bearer"}

@app.get("/verify/{token}")
def verify_email(token: str, db: Session = Depends(get_db)):
    user = auth.get_current_user(token, db)
    user.is_verified = True
    db.commit()
    return {"msg": "Email verified successfully!"}

@app.get("/api/users/me", response_model=schemas.UserResponse)
@limiter.limit("5/minute")
def read_users_me(request: Request, current_user: models.User = Depends(auth.get_current_user)):
    return current_user

@app.patch("/api/users/avatar", response_model=schemas.UserResponse)
def update_avatar(file: UploadFile = File(...), current_user: models.User = Depends(auth.get_current_user), db: Session = Depends(get_db)):
    result = cloudinary.uploader.upload(file.file)
    current_user.avatar_url = result.get("secure_url")
    db.commit()
    return current_user

# ---- CONTACTS (Restricted to owner) ----
@app.post("/contacts/", response_model=schemas.ContactResponse, status_code=201)
def create_contact(contact: schemas.ContactCreate, current_user: models.User = Depends(auth.get_current_user), db: Session = Depends(get_db)):
    return crud.create_contact(db=db, contact=contact, user_id=current_user.id)

@app.get("/contacts/", response_model=list[schemas.ContactResponse])
def get_contacts(current_user: models.User = Depends(auth.get_current_user), db: Session = Depends(get_db)):
    return crud.get_contacts(db=db, user_id=current_user.id)