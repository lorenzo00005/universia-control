from fastapi import APIRouter, Depends, HTTPException, status

from app.config import get_settings
from app.deps import get_current_user
from app.models import User
from app.schemas import FxRateOut
from app.services.fx import FxUnavailable, get_usd_blue

router = APIRouter(prefix="/fx", tags=["fx"])


@router.get("/usd-blue", response_model=FxRateOut)
def usd_blue(_: User = Depends(get_current_user)):
    """Cotización del dólar blue (venta) que se usa para convertir las ventas a USD."""
    try:
        quote = get_usd_blue()
    except FxUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    return FxRateOut(
        rate=quote.rate, source=quote.source, updated_at=quote.updated_at,
        enabled=get_settings().meta_convert_to_usd,
    )
