from backend.crud_backend import app
from backend.chat_api import router
app.include_router(router)
