from __future__ import annotations
from bot.api_requests import request_schema

from fastapi import APIRouter, Body, Header, HTTPException
from pydantic import ValidationError
from bot.order_requests import CreateOrderRequest
from bot.api_responses import OrderRead
from bot.api_requests import StatusPatch, validated
from bot.order_store import get_customer_profile
from bot.phone_lookup import normalize_ukraine_phone_digits

from bot.api_deps import (
    apply_verified_telegram_identity,
    dispatch_conflict,
    extract_bearer_token,
    optional_customer_auth,
    require_admin_auth,
    require_authenticated_session,
    require_customer_auth,
    require_customer_auth_from_bearer,
    require_order_customer_owner,
    require_order_owner_or_admin,
    require_order_participant_auth,
    require_provider_auth,
    verify_init_data_or_raise,
)
from bot.occupied_territories import is_occupied_coordinates, occupied_zone_name
from bot.order_store import (
    DispatchConflict,
    InvalidStatusTransition,
    attach_dispatch_to_order,
    attach_dispatch_to_orders,
    confirm_order_price,
    dispatch_order,
    expire_stale_and_notify,
    get_order,
    load_offers,
    load_orders,
    normalize_order_status,
    save_order,
    submit_order_review,
    update_order_status,
    update_provider_order_status,
)
from bot.realtime import publish_order_event, publish_provider_event
from bot.telegram_bot import notify_dispatch_offers, notify_order_cancelled, notify_order_created
from bot.ops_log import record_ops_event
from bot.service_details import ServiceDetailsValidationError, validate_service_details

router = APIRouter(tags=["orders"])


@router.get("/orders", response_model=list[OrderRead], response_model_exclude_unset=True)
def list_orders(
    x_pomich_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> list[dict]:
    require_admin_auth(x_pomich_admin_token, authorization)
    expire_stale_and_notify()
    return attach_dispatch_to_orders(load_orders(), load_offers())


@router.post("/orders", status_code=201, openapi_extra=request_schema(CreateOrderRequest), response_model=OrderRead, response_model_exclude_unset=True)
def create_order(payload: dict, authorization: str | None = Header(default=None), idempotency_key: str | None = Header(default=None)) -> dict:
    if not authorization and payload.get("source") != "telegram-mini-app":
        raise HTTPException(status_code=401, detail="customer_session_required")
    customer_principal = optional_customer_auth(authorization)
    try:
        payload = CreateOrderRequest.model_validate(payload).model_dump(exclude_none=True)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_context=False, include_input=False)) from exc
    from bot.order_idempotency import fingerprint, IdempotencyConflict
    if idempotency_key is not None and (not 8 <= len(idempotency_key) <= 128 or not idempotency_key.isascii()):
        raise HTTPException(status_code=422, detail="invalid_idempotency_key")
    request_hash = fingerprint(payload)
    source = payload["source"]
    init_data = payload.pop("telegramInitData", None)
    if customer_principal is not None:
        supplied_customer_id = payload.get("customerId")
        if supplied_customer_id is not None and str(supplied_customer_id) != customer_principal.subject_id:
            raise HTTPException(status_code=403, detail="customer_identity_mismatch")
        payload["customerId"] = customer_principal.subject_id

    verified_telegram = None
    if source == "telegram-mini-app":
        verified_telegram = verify_init_data_or_raise(init_data)
        # When Telegram bots are not configured, verify_init_data_or_raise returns None
        # without checking initData — require a customer bearer so anonymous clients
        # cannot create orders under an attacker-chosen customerId.
        if verified_telegram is None:
            if customer_principal is None:
                raise HTTPException(status_code=401, detail="customer_session_required")
            payload["customerId"] = customer_principal.subject_id
            payload["customerIdentity"] = {"type": "guest", "customerId": customer_principal.subject_id}
        else:
            user = verified_telegram.get("user") or {}
            telegram_user_id = str(user.get("id") or "").strip() if isinstance(user, dict) else ""
            if not telegram_user_id.isascii() or not telegram_user_id.isdigit():
                raise HTTPException(status_code=401, detail="telegram_user_missing")
            for identity_hint in ("telegramUserId", "chatId"):
                supplied = payload.get(identity_hint)
                if supplied is not None and str(supplied).strip() != telegram_user_id:
                    raise HTTPException(status_code=401, detail="telegram_user_mismatch")
            apply_verified_telegram_identity(payload, verified_telegram)
            if customer_principal is not None and payload.get("customerId") != customer_principal.subject_id:
                # Guest web session + verified Telegram Mini App: upgrade to tg-* owner.
                guest_upgrade = str(customer_principal.subject_id).startswith("guest-") and str(
                    payload.get("customerId") or ""
                ).startswith("tg-")
                if not guest_upgrade:
                    raise HTTPException(status_code=403, detail="customer_identity_mismatch")
    elif customer_principal is None:
        raise HTTPException(status_code=401, detail="customer_session_required")
    else:
        payload["customerIdentity"] = {"type": "guest", "customerId": customer_principal.subject_id}

    # Business validation is identical for every public channel.
    service = str(payload.get("service") or "").strip().lower()
    try:
        payload["serviceDetails"] = validate_service_details(service, payload.get("serviceDetails"))
    except ServiceDetailsValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    pickup_value = payload.get("customerCoordinates")
    if not isinstance(pickup_value, dict):
        raise HTTPException(status_code=422, detail="customer_coordinates_required")
    try:
        pickup_lat = float(pickup_value.get("lat"))
        pickup_lng = float(pickup_value.get("lng"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="customer_coordinates_invalid")
    if not (44.0 <= pickup_lat <= 52.5 and 22.0 <= pickup_lng <= 40.5):
        raise HTTPException(status_code=422, detail="service_area_ukraine_only")
    if service == "tow":
        destination_value = payload.get("destinationCoordinates")
        if not isinstance(destination_value, dict):
            raise HTTPException(status_code=422, detail="destination_coordinates_required")
        try:
            destination_lat = float(destination_value.get("lat"))
            destination_lng = float(destination_value.get("lng"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="destination_coordinates_invalid")
        if abs(destination_lat - pickup_lat) < 0.0001 and abs(destination_lng - pickup_lng) < 0.0001:
            raise HTTPException(status_code=422, detail="destination_must_differ_from_pickup")

    pickup = payload.get("customerCoordinates")
    if isinstance(pickup, dict):
        plat = pickup.get("lat")
        plng = pickup.get("lng")
        if is_occupied_coordinates(plat, plng):
            zone = occupied_zone_name(plat, plng) or "occupied"
            record_ops_event(
                event_type="GEO_REJECTED",
                message=f"Order pickup in occupied zone: {zone}",
                code="occupied_pickup",
                source="orders.create",
                extra={"zone": zone},
            )
            raise HTTPException(status_code=400, detail=f"order_location_in_{zone}")

    destination = payload.get("destinationCoordinates")
    if isinstance(destination, dict):
        dlat = destination.get("lat")
        dlng = destination.get("lng")
        if is_occupied_coordinates(dlat, dlng):
            zone = occupied_zone_name(dlat, dlng) or "occupied"
            record_ops_event(
                event_type="GEO_REJECTED",
                message=f"Order destination in occupied zone: {zone}",
                code="occupied_destination",
                source="orders.create",
                extra={"zone": zone},
            )
            raise HTTPException(status_code=400, detail=f"destination_in_{zone}")

    profile = get_customer_profile(str(payload.get("customerId") or "")) or {}
    verification = profile.get("verification") or {}
    phone = normalize_ukraine_phone_digits(profile.get("phone"))
    if not (str(profile.get("name") or "").strip() not in {"", "Клієнт POMICH"}
            and len(phone) == 12 and phone.startswith("380")
            and verification.get("phone") is True
            and profile.get("verificationStatus") == "verified"):
        raise HTTPException(status_code=403, detail="verified_customer_profile_required")
    if service == "mechanic" and payload["serviceDetails"]["answers"].get("issue") == "other" and len(payload.get("customerComment", "").strip()) < 5:
        raise HTTPException(status_code=422, detail="mechanic_description_required")
    # Notification recipients are taken only from verified Telegram identity.
    if verified_telegram is None:
        for key in ("chatId", "telegramUserId", "telegramUsername", "telegramFirstName", "notify"):
            payload.pop(key, None)
    payload["status"] = "searching"
    creation_state = {}
    try:
        order = save_order(payload, insert_only=True, idempotency_key=idempotency_key, request_hash=request_hash, creation_state=creation_state)
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not creation_state.get("created", True) and (order.get("dispatchState") or order.get("status") != "searching"):
        return attach_dispatch_to_order(order, load_offers())
    from bot.dispatch_jobs import enabled as async_dispatch_enabled
    if order.get("status") == "searching" and not async_dispatch_enabled():
        dispatched = dispatch_order(str(order.get("id")))
        if dispatched is not None:
            order = dispatched
            pending_offers = [
                offer
                for offer in order.get("offers", [])
                if str(offer.get("orderId") or "") == str(order.get("id")) and str(offer.get("status") or "") == "pending"
            ]
            for offer in pending_offers:
                publish_provider_event(str(offer.get("providerId") or ""), "offers.changed", {"orderId": order.get("id")})
            notify_dispatch_offers(order, pending_offers)

    if payload.get("notify") and payload.get("chatId"):
        notify_order_created(str(payload.get("chatId")), order)

    publish_order_event(order, "order.created")
    return order


@router.get("/orders/{order_id}", response_model=OrderRead, response_model_exclude_unset=True)
def read_order(
    order_id: str,
    authorization: str | None = Header(default=None),
    x_pomich_admin_token: str | None = Header(default=None),
) -> dict:
    # Auth before existence check so anonymous clients cannot probe order ids.
    if not extract_bearer_token(authorization):
        record_ops_event(
            event_type="AUTH_DENIED",
            message="Unauthenticated order read",
            order_id=order_id,
            code="auth_session_required",
            source="orders.read",
        )
        raise HTTPException(status_code=401, detail="auth_session_required")
    require_authenticated_session(authorization)
    expire_stale_and_notify()
    order = get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    require_order_participant_auth(order, authorization, x_pomich_admin_token=x_pomich_admin_token)
    return attach_dispatch_to_order(order)


@router.post("/orders/{order_id}/reviews")
def create_order_review(
    order_id: str,
    payload: dict = Body(default=None),
    authorization: str | None = Header(default=None),
    x_pomich_provider_token: str | None = Header(default=None),
) -> dict:
    body = payload or {}
    role = str(body.get("role") or body.get("authorRole") or "").strip().lower()
    rating = body.get("rating", body.get("stars"))
    comment = str(body.get("comment") or body.get("text") or "").strip()
    author_id = str(body.get("authorId") or "").strip()

    if role == "customer":
        if not author_id:
            principal = optional_customer_auth(authorization)
            if principal is None:
                raise HTTPException(status_code=401, detail="customer_session_required")
            author_id = principal.subject_id
        else:
            require_customer_auth(author_id, authorization)
    elif role == "partner":
        provider_id = author_id or str(body.get("providerId") or "").strip()
        if not provider_id:
            raise HTTPException(status_code=400, detail="providerId missing")
        require_provider_auth(provider_id, x_pomich_provider_token, authorization)
        author_id = provider_id
    else:
        raise HTTPException(status_code=400, detail="invalid_review_role")

    try:
        result = submit_order_review(
            order_id,
            author_role=role,
            rating=rating,
            comment=comment,
            author_id=author_id,
        )
        publish_order_event(result if isinstance(result, dict) else None, "order.reviewed")
        return result
    except DispatchConflict as exc:
        if exc.code == "REVIEW_FORBIDDEN":
            raise HTTPException(status_code=403, detail=exc.code) from exc
        if exc.code == "REVIEW_ALREADY_SUBMITTED":
            existing = get_order(order_id)
            if existing is not None:
                require_order_participant_auth(existing, authorization)
                return existing
        record_ops_event(
            event_type="REVIEW_FAILED",
            message=exc.message,
            order_id=order_id,
            provider_id=author_id if role == "partner" else None,
            customer_id=author_id if role == "customer" else None,
            code=exc.code,
            source="orders.reviews",
        )
        raise dispatch_conflict(exc) from exc
    except ValueError as exc:
        record_ops_event(
            event_type="REVIEW_FAILED",
            message=str(exc),
            order_id=order_id,
            code="invalid_review",
            source="orders.reviews",
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/orders/{order_id}/dispatch/retry")
def retry_order_dispatch(
    order_id: str,
    x_pomich_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict:
    if not extract_bearer_token(authorization):
        raise HTTPException(status_code=401, detail="auth_session_required")
    existing = get_order(order_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="order not found")
    require_order_owner_or_admin(existing, authorization, x_pomich_admin_token)
    try:
        order = dispatch_order(order_id, reset_auto_retry=True)
    except Exception as exc:  # noqa: BLE001 - surface as ops breadcrumb then re-raise shaped errors
        record_ops_event(
            event_type="DISPATCH_FAILED",
            message=str(exc),
            order_id=order_id,
            source="orders.dispatch.retry",
        )
        raise
    if order is None:
        record_ops_event(
            event_type="DISPATCH_FAILED",
            message="order not found",
            order_id=order_id,
            code="ORDER_NOT_FOUND",
            source="orders.dispatch.retry",
        )
        raise HTTPException(status_code=404, detail="order not found")
    publish_order_event(order, "order.dispatched")
    pending_offers = [
        offer
        for offer in load_offers()
        if str(offer.get("orderId") or "") == str(order.get("id")) and str(offer.get("status") or "") == "pending"
    ]
    for offer in pending_offers:
        publish_provider_event(str(offer.get("providerId") or ""), "offers.changed", {"orderId": order.get("id")})
    notify_dispatch_offers(order, pending_offers)
    record_ops_event(
        event_type="DISPATCH_RETRY",
        message=f"Повторний dispatch · офферів {len(pending_offers)}",
        order_id=order_id,
        source="orders.dispatch.retry",
        extra={"offersSent": len(pending_offers)},
    )
    return order


@router.post("/orders/{order_id}/confirm-price")
def confirm_order_price_endpoint(order_id: str, authorization: str | None = Header(default=None)) -> dict:
    require_customer_auth_from_bearer(authorization)
    existing = get_order(order_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="order not found")
    require_order_customer_owner(existing, authorization)
    try:
        order = confirm_order_price(order_id)
    except DispatchConflict as exc:
        raise dispatch_conflict(exc) from exc
    publish_order_event(order, "order.price_confirmed")
    return order


@router.patch("/providers/{provider_id}/orders/{order_id}/status", openapi_extra=request_schema(StatusPatch))
def provider_patch_order_status(
    provider_id: str,
    order_id: str,
    payload: dict,
    x_pomich_provider_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict:
    require_provider_auth(provider_id, x_pomich_provider_token, authorization)
    payload = validated(StatusPatch, payload)
    status = str(payload.get("status") or "").strip()
    if not status:
        raise HTTPException(status_code=400, detail="status missing")
    try:
        order = update_provider_order_status(provider_id, order_id, status)
    except (DispatchConflict, InvalidStatusTransition, ValueError) as exc:
        code = getattr(exc, "code", None) or "status_transition"
        record_ops_event(
            event_type="STATUS_UPDATE_FAILED",
            message=str(exc),
            order_id=order_id,
            provider_id=provider_id,
            code=str(code),
            source="providers.orders.status",
            extra={"targetStatus": status},
        )
        if isinstance(exc, DispatchConflict):
            raise dispatch_conflict(exc) from exc
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    normalized = normalize_order_status(order.get("status"))
    if normalized in {"completed", "cancelled"}:
        publish_provider_event(provider_id, "offers.changed", {"orderId": order_id, "action": "terminal"})
    if normalized == "cancelled":
        notify_order_cancelled(order)
        publish_order_event(order, "order.cancelled")
    else:
        publish_order_event(order, "order.status")
    return order


@router.post("/orders/{order_id}/cancel")
def cancel_order(
    order_id: str,
    x_pomich_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict:
    if not extract_bearer_token(authorization):
        raise HTTPException(status_code=401, detail="auth_session_required")
    existing = get_order(order_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="order not found")
    require_order_owner_or_admin(existing, authorization, x_pomich_admin_token)
    try:
        order = update_order_status(order_id, "cancelled")
    except (InvalidStatusTransition, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    payload = attach_dispatch_to_order(order)
    notify_order_cancelled(payload)
    publish_order_event(payload, "order.cancelled")
    return payload


@router.patch("/orders/{order_id}/status", openapi_extra=request_schema(StatusPatch))
def patch_order_status(
    order_id: str,
    payload: dict,
    x_pomich_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict:
    require_admin_auth(x_pomich_admin_token, authorization)
    payload = validated(StatusPatch, payload)
    status = str(payload.get("status") or "").strip()
    if not status:
        raise HTTPException(status_code=400, detail="status missing")

    try:
        order = update_order_status(order_id, status)
    except (InvalidStatusTransition, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    result = attach_dispatch_to_order(order)
    if normalize_order_status(result.get("status")) == "cancelled":
        notify_order_cancelled(result)
        publish_order_event(result, "order.cancelled")
    else:
        publish_order_event(result, "order.status")
    return result


@router.get("/orders/{order_id}/support")
def order_support_cases(order_id: str, authorization: str | None = Header(default=None)) -> list[dict]:
    from bot.support_store import list_cases
    require_customer_auth_from_bearer(authorization)  # no order-id oracle for anonymous callers
    order = get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    require_order_customer_owner(order, authorization)
    return list_cases(order_id=order_id)


@router.post("/orders/{order_id}/support")
def create_order_support_case(order_id: str, payload: dict, authorization: str | None = Header(default=None)) -> dict:
    from bot.api_requests import SupportCaseCreate
    from bot.support_store import create_case, SupportCaseOwnerUnavailable
    require_customer_auth_from_bearer(authorization)  # no order-id oracle for anonymous callers
    order = get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    principal = require_order_customer_owner(order, authorization)
    payload = validated(SupportCaseCreate, payload)
    description = payload["description"].strip()
    if len(description) < 5:
        raise HTTPException(status_code=422, detail="description_required")
    # Unique order_id makes network retries idempotent; creating a case never cancels a ride.
    try:
        return create_case(order, principal.subject_id, payload["reason"], description)
    except SupportCaseOwnerUnavailable as exc:
        raise HTTPException(status_code=403, detail="customer_profile_unavailable") from exc
