import uvicorn
from server import app
from config import settings

if __name__ == "__main__":
    print(f"Starting GBR Review Scraper on {settings.HOST}:{settings.PORT}")
    uvicorn.run(app, host=settings.HOST, port=settings.PORT)
