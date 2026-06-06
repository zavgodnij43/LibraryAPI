from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt  # Для відлову помилок PyJWT
from fastapi import Depends, FastAPI, HTTPException, Query, status, Response
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

# Підключаємо локальні модулі
from db import crud, models, schemas
from db.database import SessionLocal, engine

SECRET_KEY = "SUPER_SECRET_KEY_KOTYKY_123"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

# Створення таблиць в БД
models.Base.metadata.create_all(bind=engine)

app = FastAPI(title="Library API")


# --- ГЛУШИМО ПОМИЛКУ 404 ДЛЯ FAVICON ---
@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)  # Повертає "No Content", консоль буде чистою


# --- ДЕБАГ ПОМИЛКИ 422 В КОНСОЛЬ ---
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc: RequestValidationError):
    # Цей принт покаже точну причину помилки 422 у вашому терміналі PyCharm!
    print("\n❌ [Валідація 422] Помилка вхідних даних:")
    for error in exc.errors():
        print(loc := f" -> Поле: {'.'.join(str(x) for x in error['loc'])}")
        print(f"    Помилка: {error['msg']}\n")

    return JSONResponse(
        status_code=422,
        content={"detail": exc.errors(), "body": exc.body},
    )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Тимчасове локальне сховище (в пам'яті)
library: dict = {}


class Book(BaseModel):
    title: str = Field(..., title="Назва книги", min_length=1)
    pages: int = Field(..., title="Кількість сторінок", gt=10, le=1000)
    author: str = Field(..., title="Ім'я автора", min_length=5)


class Message(BaseModel):
    message: str


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=ACCESS_TOKEN_EXPIRE_MINUTES
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


async def get_current_user(
        token: Annotated[str, Depends(oauth2_scheme)],
        db: Session = Depends(get_db),
):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        login: str = payload.get("sub")
        if login is None:
            raise credentials_exception
    except (jwt.InvalidTokenError, Exception):
        raise credentials_exception

    user = crud.get_user(db, login=login)
    if user is None:
        raise credentials_exception
    return user


# --- АВТОРИЗАЦІЯ ТА КОРИСТУВАЧІ ---

@app.post("/register/", response_model=schemas.User)
def register_user(user: schemas.UserCreate, db: Session = Depends(get_db)):
    if crud.get_user(db, login=user.login):
        raise HTTPException(status_code=400, detail="Login already registered")
    return crud.create_user(db=db, user=user)


@app.post("/token/", response_model=schemas.Token)
async def login_for_access_token(
        form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
        db: Session = Depends(get_db),
):
    user = crud.authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect login or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token = create_access_token(data={"sub": user.login})
    return {"access_token": access_token, "token_type": "bearer"}


@app.get("/protected/")
async def protected_route(
        current_user: Annotated[models.User, Depends(get_current_user)],
):
    return {
        "msg": f"{current_user.login}, welcome to the secure panel!",
        "your_rights": current_user.rights,
    }


# --- РОБОТА З АВТОРАМИ (БАЗА ДАНИХ) ---

@app.post("/authors/", response_model=schemas.Author)
def create_author(author: schemas.AuthorCreate, db: Session = Depends(get_db)):
    return crud.create_author(db=db, author=author)


@app.get("/authors/", response_model=list[schemas.Author])
def read_authors(
        skip: int = 0, limit: int = 100, db: Session = Depends(get_db)
):
    return crud.get_authors(db, skip=skip, limit=limit)


@app.get("/authors/{author_id}", response_model=schemas.Author)
def read_author(author_id: int, db: Session = Depends(get_db)):
    db_author = crud.get_author(db, author_id=author_id)
    if db_author is None:
        raise HTTPException(status_code=404, detail="Author not found")
    return db_author


# --- РОБОТА З КНИГАМИ (БАЗА ДАНИХ) ---

@app.post("/authors/{author_id}/books/", response_model=schemas.Book)
def create_book_for_author(
        author_id: int, book: schemas.BookCreate, db: Session = Depends(get_db)
):
    return crud.create_author_book(db=db, book=book, author_id=author_id)


@app.get("/books/db", response_model=list[schemas.Book])
def read_books(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    return crud.get_books(db, skip=skip, limit=limit)


# --- РОБОТА З КНИГАМИ (ЛОКАЛЬНИЙ СЛОВНИК LIBRARY) ---

@app.get("/")
async def root():
    return {"message": "Library API працює!", "docs_url": "/docs"}


@app.post("/books/local", response_model=Book)
async def create_book(book: Book):
    key = book.author.strip().lower()
    library.setdefault(key, []).append(book)
    return book


@app.get("/books/local", response_model=list[Book])
async def get_books_local(author: str = Query(..., title="Автор")):
    key = author.strip().lower()
    if key not in library:
        raise HTTPException(status_code=404, detail="Автор не знайдений")
    return library[key]


@app.put("/books/local", response_model=Message)
async def update_book(book: Book):
    key = book.author.strip().lower()
    if key not in library:
        raise HTTPException(status_code=404, detail="Автора не знайдено")
    for b in library[key]:
        if b.title.strip().lower() == book.title.strip().lower():
            b.pages = book.pages
            return {"message": "Книга оновлена"}
    raise HTTPException(status_code=404, detail="Книгу не знайдено")


@app.delete("/books/local", response_model=Message)
async def delete_book(title: str = Query(...), author: str = Query(...)):
    key = author.strip().lower()
    target = title.strip().lower()
    if key not in library:
        raise HTTPException(status_code=404, detail="Автора не знайдено")
    for b in library[key]:
        if b.title.strip().lower() == target:
            library[key].remove(b)
            if not library[key]:
                del library[key]
            return {"message": f"Книгу '{title}' успішно видалено"}
    raise HTTPException(status_code=404, detail="Книгу не знайдено")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)