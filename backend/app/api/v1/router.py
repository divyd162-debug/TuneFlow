from fastapi import APIRouter

from app.api.v1.health import router as health_router
from app.modules.auth.router import router as auth_router
from app.modules.catalog.router import router as catalog_router
from app.modules.library.router import router as library_router
from app.modules.media.router import router as media_router
from app.modules.playback.router import router as playback_router
from app.modules.playlists.router import router as playlists_router
from app.modules.search.router import router as search_router
from app.modules.users.router import router as users_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(users_router)
api_v1_router.include_router(catalog_router)
api_v1_router.include_router(library_router)
api_v1_router.include_router(media_router)
api_v1_router.include_router(playback_router)
api_v1_router.include_router(playlists_router)
api_v1_router.include_router(search_router)
