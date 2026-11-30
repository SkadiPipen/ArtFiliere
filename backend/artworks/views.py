from messaging.platform_defaults import current_defaults
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny

from authentication.views import AuthenticatedAPIView
from authentication.permissions import IsArtist, IsCreativeModerator, IsPlatformAdmin
from users.models import User
from .models import Artwork, ArtworkReviewLog, ArtworkSimilarityMatch
from .serializers import ArtworkSerializer
from .tagging import generate_tags, validate_final_tags
from .metadata import artwork_metadata
from .categories import CATEGORIES, validate_categories
from django.db import IntegrityError, transaction
from django.db.models import Avg, Q, F
from rest_framework.views import APIView
from fulfillment.models import PurchaseReview
from .hashing import (
    calculate_feature_match_score,
    calculate_color_similarity_score,
    calculate_phash_distance,
    compute_difference_hash,
    compute_edge_hash,
    compute_perceptual_hash,
    compute_sha256,
    is_review_worthy,
    load_image,
    similarity_confidence,
)
from datetime import timedelta
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.conf import settings
from .ai_detector import DetectorUnavailable, ScreeningPending, screen_upload, screening_configuration


def remove_listing(artwork):
    if artwork.payment_sessions.filter(status='pending').exists():
        return 'Wait for the open checkout to finish before taking down this post.'
    auctions = list(artwork.auction_listings.select_for_update().exclude(status__in=['CANCELLED', 'SETTLED']))
    if any(auction.status in ('PAYMENT_PENDING', 'BACKUP_OFFER') or auction.bids.exists() for auction in auctions):
        return 'An auction with bids or a pending winner must finish before this post can be taken down.'
    artwork.auction_listings.filter(pk__in=[auction.pk for auction in auctions]).update(status='CANCELLED')
    artwork.status = Artwork.Status.REMOVED
    artwork.save(update_fields=['status', 'updated_at'])
    return None


class ArtworkTakedownView(AuthenticatedAPIView):
    permission_classes = [IsCreativeModerator | IsPlatformAdmin]

    @transaction.atomic
    def post(self, request, artwork_id):
        from messaging.models import Agreement
        from notifications.models import UserNotification

        actor = self.get_request_user(request)
        if getattr(actor, 'view_only', False):
            return Response({'error': 'Your account has view-only access.'}, status=403)
        artwork = Artwork.objects.select_for_update().filter(pk=artwork_id).first()
        if not artwork:
            return Response({'error': 'Artwork not found.'}, status=404)
        if artwork.status == Artwork.Status.REMOVED:
            return Response({'status': artwork.status})
        if artwork.status != Artwork.Status.APPROVED:
            return Response({'error': 'Only approved posts can be taken down.'}, status=409)
        reason = request.data.get('reason')
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            return Response({'error': 'Enter a takedown reason of 1 to 500 characters.'}, status=400)
        reason = reason.strip()
        error = remove_listing(artwork)
        if error:
            return Response({'error': error}, status=409)

        ArtworkReviewLog.objects.create(artwork=artwork, actor=actor, action='takedown',
                                        previous_status=Artwork.Status.APPROVED, new_status=artwork.status, reason=reason)
        recipients = {artwork.artist_id: None}
        agreements = Agreement.objects.filter(artwork=artwork, status=Agreement.Status.ACCEPTED,
                                               artist_signed_at__isnull=False, buyer_signed_at__isnull=False)
        for agreement_id, buyer_id, artist_id in agreements.order_by('-pk').values_list('pk', 'buyer_id', 'artist_id'):
            recipients.setdefault(buyer_id, agreement_id)
            recipients.setdefault(artist_id, agreement_id)
        if artwork.art_type == 'digital':
            for buyer_id, artist_id, agreement_id in artwork.payment_sessions.filter(status='paid').values_list(
                'buyer_id', 'artist_id', 'agreement_id'
            ):
                recipients.setdefault(buyer_id, agreement_id)
                recipients.setdefault(artist_id, agreement_id)
        UserNotification.objects.bulk_create([
            UserNotification(user_id=user_id, artwork=artwork, agreement_id=agreement_id,
                             title='Artwork post taken down',
                             message=f'“{artwork.title}” was removed from public listings. Reason: {reason}\n\nExisting licenses and purchases remain accessible from your account.')
            for user_id, agreement_id in recipients.items()
        ])
        return Response({'status': artwork.status})


def resolve_artwork_appeals(artwork, actor, message):
    from wallets.models import SupportTicket, SupportReply

    appeals = SupportTicket.objects.select_for_update().filter(
        artwork=artwork, requester_id=artwork.artist_id, concern='rejected_artwork',
    ).exclude(status__in=[SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED])
    for appeal in appeals:
        SupportReply.objects.create(ticket=appeal, sender=actor, message=message)
        appeal.status = SupportTicket.Status.RESOLVED
        appeal.save(update_fields=['status', 'updated_at'])


class ArtworkRepostView(AuthenticatedAPIView):
    permission_classes = [IsCreativeModerator | IsPlatformAdmin]

    @transaction.atomic
    def post(self, request, artwork_id):
        from notifications.models import UserNotification

        actor = self.get_request_user(request)
        if getattr(actor, 'view_only', False):
            return Response({'error': 'Your account has view-only access.'}, status=403)
        artwork = Artwork.objects.select_for_update().filter(pk=artwork_id).first()
        if not artwork:
            return Response({'error': 'Artwork not found.'}, status=404)
        if artwork.status == Artwork.Status.APPROVED:
            return Response({'status': artwork.status})
        if artwork.status != Artwork.Status.REMOVED:
            return Response({'error': 'Only posts that were taken down can be reposted.'}, status=409)

        last_decision = artwork.review_logs.filter(
            action__in=['approved', 'declined', 'takedown', 'repost']
        ).order_by('-created_at', '-pk').first()
        previously_approved = last_decision and (
            last_decision.previous_status == Artwork.Status.APPROVED if last_decision.action == 'takedown'
            else last_decision.new_status == Artwork.Status.APPROVED
        )
        if not previously_approved or artwork.automated_block_reason:
            return Response({'error': 'Reposting requires a previously approved post with no automatic block.'}, status=409)

        if artwork.sale_type != Artwork.PORTFOLIO_ONLY and any(
            'AUCTION' in (value or '').upper() for value in (artwork.sale_type, artwork.category)
        ):
            auctions = list(artwork.auction_listings.select_for_update().filter(status='CANCELLED'))
            if not artwork.auction_listings.filter(status='SETTLED').exists():
                now = timezone.now()
                if len(auctions) != 1 or auctions[0].end_time <= now or auctions[0].bids.exists():
                    return Response({'error': 'This auction cannot be reopened. Submit a new auction for review.'}, status=409)
                auction = auctions[0]
                auction.status = 'SCHEDULED' if auction.start_time > now else 'ACTIVE'
                auction.save(update_fields=['status'])

        artwork.status = Artwork.Status.APPROVED
        artwork.save(update_fields=['status', 'updated_at'])
        ArtworkReviewLog.objects.create(artwork=artwork, actor=actor, action='repost',
                                        previous_status=Artwork.Status.REMOVED, new_status=artwork.status)
        UserNotification.objects.create(user_id=artwork.artist_id, artwork=artwork, title='Artwork post restored',
                                        message=f'Your post “{artwork.title}” has been restored.')
        resolve_artwork_appeals(artwork, actor, 'Your appeal was accepted. Your artwork post has been restored.')
        return Response({'status': artwork.status})


class ArtworkView(AuthenticatedAPIView):
    def get_permissions(self):
        if self.request.method in ("POST", "PATCH", "DELETE"):
            return [IsArtist()]
        return [AllowAny()]

    def get(self, request, artwork_id=None):
        if artwork_id:
            try:
                artwork = Artwork.objects.select_related("artist").get(id=artwork_id)
                user = self.get_request_user(request)
                include_sim = bool(user and user.role == User.Role.CREATIVE_MODERATOR)
                owner = bool(user and user.id == artwork.artist_id)
                if artwork.status != Artwork.Status.APPROVED and not (include_sim or owner):
                    return Response({'error': 'Artwork not found.'}, status=404)
                return Response(ArtworkSerializer(artwork, context={"include_similarity": include_sim, 'include_screening': owner}).data)
            except Artwork.DoesNotExist:
                return Response({"error": "Artwork not found."}, status=status.HTTP_404_NOT_FOUND)

        user = self.get_request_user(request)
        mine = request.query_params.get("mine") == "1"
        artworks = Artwork.objects.select_related("artist")

        if mine:
            if not user:
                return Response(
                    {"error": "Authentication is required."},
                    status=status.HTTP_401_UNAUTHORIZED,
                )
            artworks = artworks.filter(artist=user)
        elif user and user.role == User.Role.CREATIVE_MODERATOR:
            artworks = artworks.all()
        else:
            from .availability import restricted_artwork_ids
            artworks = artworks.filter(status=Artwork.Status.APPROVED).exclude(sale_type=Artwork.PORTFOLIO_ONLY).exclude(pk__in=restricted_artwork_ids())

        return Response(ArtworkSerializer(
            artworks, many=True,
            context={"include_similarity": bool(user and user.role == User.Role.CREATIVE_MODERATOR), 'include_screening': mine},
        ).data)

    @transaction.atomic
    def delete(self, request, artwork_id=None):
        user = self.get_request_user(request)
        if getattr(user, 'view_only', False):
            return Response({'error': 'Your account has view-only access.'}, status=403)
        artwork = Artwork.objects.select_for_update().filter(pk=artwork_id, artist=user).first()
        if not artwork:
            return Response({'error': 'Artwork not found.'}, status=404)
        if artwork.status == Artwork.Status.REMOVED:
            return Response(status=204)
        previous_status = artwork.status
        error = remove_listing(artwork)
        if error:
            return Response({'error': error}, status=409)
        ArtworkReviewLog.objects.create(artwork=artwork, actor=user, action='takedown',
                                        previous_status=previous_status, new_status=artwork.status)
        return Response(status=204)

    def patch(self, request, artwork_id=None):
        user = self.get_request_user(request)
        artwork = Artwork.objects.filter(pk=artwork_id, artist=user).first()
        if not artwork:
            return Response({'error': 'Artwork not found.'}, status=404)
        if artwork.status == Artwork.Status.REMOVED or artwork.automated_block_reason:
            return Response({'error': 'Automatically blocked submissions are read-only.'}, status=409)
        if set(request.data) != {'categories'}:
            return Response({'error': 'This action updates artwork categories only.'}, status=400)
        try:
            selected = validate_categories(request.data)
        except ValueError as error:
            return Response({'error': str(error)}, status=400)
        artwork.categories = selected
        artwork.category = CATEGORIES[selected[0]]['label']
        artwork.save(update_fields=['categories', 'category', 'updated_at'])
        return Response(ArtworkSerializer(artwork).data)

    @transaction.atomic
    def post(self, request):
        user = self.get_request_user(request)
        sale_type = request.data.get("sale_type", "Direct Sell")
        portfolio_only = sale_type == Artwork.PORTFOLIO_ONLY
        required = ["title", "description", "image_data"]
        if not portfolio_only:
            required.append("price")
        missing = [field for field in required if not request.data.get(field)]
        if missing:
            return Response(
                {"error": f"Missing required artwork fields: {', '.join(missing)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            selected_categories = validate_categories(request.data)
            final_tags = validate_final_tags(
                request.data.get("selected_ai_tags", []),
                request.data.get("custom_tags", []),
            )
        except ValueError as error:
            return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)

        art_type = request.data.get("art_type")
        if art_type not in ("digital", "physical"):
            return Response({"error": "Choose a valid artwork type."}, status=status.HTTP_400_BAD_REQUEST)
        from .inventory import listing_inventory
        try:
            inventory = listing_inventory(request.data, art_type, sale_type)
            if (
                sale_type == "Auction"
                and inventory["physical_format"] != "original"
                and request.data.get("auction_exclusivity", "non_exclusive") != "non_exclusive"
            ):
                raise ValueError("Print auctions must use non-exclusive terms.")
            metadata = artwork_metadata(
                request.data,
                art_type,
                required="medium" in request.data or "dimensions" in request.data,
            )
        except ValueError as error:
            return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)

        auction_template = None
        auction_terms = ""
        auction_license_type = "personal"
        auction_exclusivity = "non_exclusive"
        auction_delivery_type = art_type
        auction_start_time = None
        auction_end_time = None
        if sale_type == "Auction":
            from messaging.models import AgreementTemplate

            if request.data.get("auction_terms_confirmed") is not True:
                return Response(
                    {"error": "Review and confirm the auction Terms & Agreements before submitting."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            auction_terms = (request.data.get("auction_terms") or "").strip()
            if not auction_terms:
                return Response({"error": "Auction agreement terms are required."}, status=status.HTTP_400_BAD_REQUEST)
            if len(auction_terms) > 12000:
                return Response({"error": "Auction agreement terms must be 12,000 characters or fewer."}, status=status.HTTP_400_BAD_REQUEST)
            auction_license_type = request.data.get("auction_license_type", "personal")
            auction_exclusivity = request.data.get("auction_exclusivity", "non_exclusive")
            auction_delivery_type = request.data.get("auction_delivery_type", art_type)
            valid = {
                "auction_license_type": {"personal", "commercial"},
                "auction_exclusivity": {"non_exclusive", "exclusive", "sole"},
                "auction_delivery_type": {"digital", "physical"},
            }
            selected = {
                "auction_license_type": auction_license_type,
                "auction_exclusivity": auction_exclusivity,
                "auction_delivery_type": auction_delivery_type,
            }
            if any(value not in valid[field] for field, value in selected.items()):
                return Response({"error": "Choose valid auction agreement options."}, status=status.HTTP_400_BAD_REQUEST)
            auction_template = AgreementTemplate.objects.filter(
                id=request.data.get("auction_agreement_template_id"), is_active=True
            ).first()
            if not auction_template:
                return Response({"error": "The selected platform agreement template is unavailable. Refresh and try again."}, status=status.HTTP_400_BAD_REQUEST)
            from auctions.licensing import request_document
            from messaging.signature_images import signature_image
            auction_document, auction_document_hash = request_document(user, request.data)
            signature_name = request.data.get('auction_signature_name', '')
            if not isinstance(signature_name, str) or not 2 <= len(signature_name.strip()) <= 200 or request.data.get('auction_signature_consent') is not True:
                return Response({'error': 'Review the auction document, enter your name and consent to sign.'}, status=400)
            if request.data.get('auction_document_hash') != auction_document_hash:
                return Response({'error': 'The auction agreement changed. Review and sign it again.'}, status=409)
            try:
                auction_signature_image = signature_image(request.data)
            except ValueError as error:
                return Response({'error': str(error)}, status=400)
            auction_start_time = parse_datetime(request.data.get("starting_time") or "")
            auction_end_time = parse_datetime(request.data.get("end_time") or "")
            if not auction_start_time or not auction_end_time:
                return Response({"error": "Choose both an auction start and end date."}, status=status.HTTP_400_BAD_REQUEST)
            manila = ZoneInfo('Asia/Manila')
            now = timezone.now()
            if timezone.is_naive(auction_start_time):
                auction_start_time = timezone.make_aware(auction_start_time, manila)
            if timezone.is_naive(auction_end_time):
                auction_end_time = timezone.make_aware(auction_end_time, manila)
            if timezone.localdate(auction_start_time, manila) < timezone.localdate(now, manila):
                return Response({"error": "The auction start date cannot be before today."}, status=status.HTTP_400_BAD_REQUEST)
            if auction_end_time <= auction_start_time:
                return Response({"error": "The auction end date must be later than the start date."}, status=status.HTTP_400_BAD_REQUEST)
            if auction_end_time <= now:
                return Response({"error": "The auction must end in the future."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if sale_type == "Auction":
                # An auction begins at an artist-chosen bid. Its price is not
                # derived from the artist's production hours.
                listing_price = Decimal(str(request.data.get("starting_bid") or request.data["price"]))
                if not listing_price.is_finite() or listing_price <= 0 or listing_price > Decimal("99999999.99"):
                    raise ValueError()
                listing_price = listing_price.quantize(Decimal("0.01"))
                hours = None
                rate = None
                materials = Decimal("0")
            elif portfolio_only:
                listing_price = materials = Decimal("0")
                hours = rate = None
            else:
                hours = Decimal(str(request.data.get("hours", "")))
                rate = Decimal(str(request.data.get("hourly_rate", "")))
                materials = Decimal(str(request.data.get("material_cost", "0")))
                if not all(x.is_finite() for x in (hours, rate, materials)) or hours <= 0 or rate <= 0 or materials < 0 or hours > 999999 or rate > 99999999 or materials > 99999999:
                    raise ValueError()
                if any(value != value.quantize(Decimal("0.01")) for value in (hours, rate, materials)):
                    raise ValueError()
                if art_type == "digital":
                    materials = Decimal("0")
                cost = hours * rate + materials
                listing_price = (cost * Decimal("1.1")).quantize(Decimal("0.01"))
                if listing_price > Decimal("99999999.99"):
                    raise ValueError()
        except (InvalidOperation, ValueError):
            message = "Enter a valid starting bid." if sale_type == "Auction" else "Enter valid hours, hourly rate, material costs, and artwork type."
            return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)

        try:
            sha256_hash = compute_sha256(request.data["image_data"])
            perceptual_hash = compute_perceptual_hash(request.data["image_data"])
            difference_hash = compute_difference_hash(request.data["image_data"])
            edge_hash = compute_edge_hash(request.data["image_data"])
        except ValueError:
            return Response(
                {"error": "The uploaded image could not be processed."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        additional_images = request.data.get("additional_images", [])
        if not isinstance(additional_images, list) or len(additional_images) > 3:
            return Response(
                {"error": "Upload up to three additional artwork images."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            # Gallery images help buyers inspect the work. The cover image alone
            # remains the item used for similarity checks and blockchain proof.
            for gallery_image in additional_images:
                load_image(gallery_image)
        except (TypeError, ValueError):
            return Response(
                {"error": "One of the additional images could not be processed."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        duplicate = (
            Artwork.objects.filter(sha256_hash=sha256_hash)
            .select_related("artist")
            .first()
        )
        try:
            ai_screening = screen_upload(request.data['image_data'], additional_images)
        except (ValueError, TypeError) as error:
            return Response({'error': str(error)}, status=400)
        except DetectorUnavailable as error:
            return Response({'error': str(error), 'code': getattr(error, 'code', 'screening_unavailable')}, status=503)

        bid_increment = request.data.get("bid_increment") or 100.00
        starting_time = auction_start_time if sale_type == "Auction" else request.data.get("starting_time") or None
        end_time = auction_end_time if sale_type == "Auction" else request.data.get("end_time") or None

        try:
            with transaction.atomic():
                artwork = Artwork.objects.create(
                    artist=user,
                    title=request.data["title"].strip(),
                    description=request.data["description"].strip(),
                    category=CATEGORIES[selected_categories[0]]['label'],
                    categories=selected_categories,
                    tags=final_tags,
                    price=listing_price,
                    hours=hours,
                    hourly_rate=rate,
                    material_cost=materials,
                    art_type=art_type,
                    **inventory,
                    **metadata,
                    image_data=request.data["image_data"],
                    additional_images=additional_images,
                    # Retain duplicate attempts as private evidence without taking
                    # over the original's unique fingerprint / provenance identity.
                    sha256_hash=None if duplicate else sha256_hash,
                    ai_screening=ai_screening,
                    perceptual_hash=perceptual_hash,
                    difference_hash=difference_hash,
                    edge_hash=edge_hash,
                    sale_type=sale_type,
                    bid_increment=bid_increment,
                    starting_time=starting_time,
                    end_time=end_time,
                )
        except IntegrityError:
            return Response(
                {
                    "error": "This exact image has already been uploaded to the platform."
                },
                status=status.HTTP_409_CONFLICT,
            )

        category_str = str(artwork.category or "").upper()
        sale_type_str = str(sale_type or "").upper()
        if sale_type == "Auction":
            from auctions.models import AuctionListing

            now = timezone.now()

            raw_start = artwork.starting_time 
            if isinstance(raw_start, str): 
                start_time = parse_datetime(raw_start) or now
            else: 
                start_time = raw_start or now 
                
            if timezone.is_naive(start_time): 
                start_time = timezone.make_aware(start_time) 
                
            raw_end = artwork.end_time 
            if isinstance(raw_end, str): 
                end_time = parse_datetime(raw_end) or (start_time + timedelta(days=3)) 
            else: 
                end_time = raw_end or (start_time + timedelta(days=3)) 
                
            if timezone.is_naive(end_time): 
                end_time = timezone.make_aware(end_time) 

            increment = artwork.bid_increment or 100.00
            start_bid = float(artwork.price)

            AuctionListing.objects.update_or_create(
                artwork_id=artwork.id,
                defaults={
                    "artist_id": artwork.artist_id or getattr(artwork.artist, 'id', None),
                    "starting_bid": start_bid,
                    "current_bid": start_bid,
                    "bid_increment": float(increment),
                    "start_time": start_time,
                    "end_time": end_time,
                    # The listing exists so its configuration is retained, but
                    # it cannot be discovered or bid on until moderation.
                    "status": "PENDING_APPROVAL",
                    "is_physical": artwork.art_type == "physical",
                    "license_type": auction_license_type,
                    "exclusivity": auction_exclusivity,
                    "delivery_type": auction_delivery_type,
                    "terms_snapshot": auction_terms,
                    "platform_defaults_snapshot": current_defaults(),
                    "agreement_template": auction_template,
                    'signed_document': auction_document,
                    'signed_document_hash': auction_document_hash,
                    'artist_signature': signature_name.strip(),
                    'artist_signature_image': auction_signature_image,
                    'artist_signed_at': timezone.now(),
                },
            )

        if duplicate:
            ArtworkSimilarityMatch.objects.create(
                artwork=artwork, reference_artwork=duplicate, phash_distance=0,
                dhash_distance=0, edge_hash_distance=0, feature_match_score=1,
                color_similarity_score=1, confidence_score=1,
                review_status=ArtworkSimilarityMatch.ReviewStatus.AUTO_BLOCKED,
                review_note='Identical file fingerprint. Automatic publication block.',
                reviewed_at=timezone.now(),
            )
            artwork.automated_block_reason = 'exact_duplicate'
        else:
            _create_similarity_matches(artwork)
        if artwork.automated_block_reason:
            artwork.status = Artwork.Status.DECLINED
            strongest = artwork.similarity_matches.filter(review_status=ArtworkSimilarityMatch.ReviewStatus.AUTO_BLOCKED).order_by('-confidence_score').first()
            artwork.decline_reason = (
                'Identical file already submitted (100% file match).'
                if duplicate else
                f'Suspected duplicate: visual similarity index {strongest.confidence_score:.1%} reached the '
                f'{settings.ARTWORK_AUTO_SIMILARITY_THRESHOLD:.0%} auto-decline threshold, with geometric verification and multiple matching signals. '
                'A moderator can reconsider this decision. You may appeal through Activities or Support with original process files or proof of permission.'
            ) + ' This submission remains unpublished. Similarity is not proof of plagiarism or infringement.'
            artwork.save(update_fields=['status', 'decline_reason', 'automated_block_reason', 'updated_at'])
            artwork.auction_listings.filter(status='PENDING_APPROVAL').update(status='CANCELLED')
            from notifications.models import UserNotification
            UserNotification.objects.create(user=user, artwork=artwork, title='Artwork automatically blocked', message=artwork.decline_reason)
        ArtworkReviewLog.objects.create(
            artwork=artwork, actor=None if artwork.automated_block_reason else user,
            action='auto_blocked' if artwork.automated_block_reason else 'submitted',
            new_status=artwork.status, reason=artwork.decline_reason,
        )
        payload = ArtworkSerializer(artwork, context={'include_screening': True}).data
        if artwork.automated_block_reason:
            payload['message'] = artwork.decline_reason
        elif ai_screening['status'] == 'review_required':
            payload['message'] = 'Your submission was flagged for moderator review. If approved, it will be published with the AI generated label.'
        elif artwork.similarity_matches.filter(review_status=ArtworkSimilarityMatch.ReviewStatus.PENDING).exists():
            payload["similarity_review_required"] = True
            payload["message"] = "Your artwork was submitted and is awaiting similarity review before it can be approved."
        return Response(payload, status=status.HTTP_201_CREATED)


class ArtworkReviewsView(APIView):
    """Public, verified-purchase feedback for one artwork; no reviewer contact data."""

    def get(self, request, artwork_id):
        if not Artwork.objects.filter(id=artwork_id, status=Artwork.Status.APPROVED).exists():
            return Response({"error": "Artwork not found."}, status=status.HTTP_404_NOT_FOUND)
        reviews = PurchaseReview.objects.filter(
            payment__artwork_id=artwork_id,
            payment__status="paid",
        ).select_related("payment__buyer").order_by("-created_at")
        summary = reviews.aggregate(average=Avg("artwork_rating"))
        return Response({
            "average_rating": round(float(summary["average"]), 1) if summary["average"] is not None else None,
            "review_count": reviews.count(),
            "reviews": [{
                "rating": review.artwork_rating,
                "artist_rating": review.artist_rating,
                "artist_comment": review.artist_comment,
                "images": review.images,
                "comment": review.artwork_comment or review.comment,
                "reviewer": (review.payment.buyer.first_name or "Verified buyer").strip(),
                "created_at": review.created_at.isoformat(),
                "verified_purchase": True,
            } for review in reviews[:20]],
        })


class ArtworkTagSuggestionView(AuthenticatedAPIView):
    permission_classes = [IsArtist]

    def post(self, request):
        description = (request.data.get("description") or "").strip()
        if len(description) < 20:
            return Response(
                {"error": "Add a more detailed description before generating tags."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            return Response({"tags": generate_tags(description)})
        except RuntimeError as error:
            return Response(
                {"error": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE
            )


class AuctionAgreementDefaultsView(AuthenticatedAPIView):
    """Returns the editable platform template used to start an auction agreement."""

    permission_classes = [IsArtist]

    def get(self, request):
        from messaging.models import AgreementTemplate

        template = AgreementTemplate.objects.filter(is_active=True).order_by("-updated_at").first()
        if not template:
            return Response(
                {"error": "No active platform agreement template is configured."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({"id": template.id, "name": template.name, "body": template.body})


class AuctionAgreementPreviewView(AuthenticatedAPIView):
    permission_classes = [IsArtist]

    def post(self, request):
        from auctions.licensing import request_document
        document, digest = request_document(self.get_request_user(request), request.data)
        return Response({'document': document, 'document_hash': digest})


class ArtworkReviewView(AuthenticatedAPIView):
    permission_classes = [IsCreativeModerator]

    @transaction.atomic
    def patch(self, request, artwork_id):
        from django.utils import timezone
        moderator = self.get_request_user(request)

        review_status = request.data.get("status")
        if review_status not in {Artwork.Status.APPROVED, Artwork.Status.DECLINED}:
            return Response(
                {"error": "Status must be approved or declined."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        reason = (request.data.get("decline_reason") or "").strip()
        if review_status == Artwork.Status.DECLINED and not reason:
            return Response(
                {"error": "A reason is required when declining artwork."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            artwork = Artwork.objects.select_for_update(of=("self",)).select_related("artist").get(id=artwork_id)
        except Artwork.DoesNotExist:
            return Response(
                {"error": "Artwork not found."}, status=status.HTTP_404_NOT_FOUND
            )

        if artwork.status == Artwork.Status.REMOVED:
            return Response({'error': 'This post was taken down.'}, status=409)
        legacy_ai_block = artwork.automated_block_reason == 'high_ai_score'
        legacy_similarity_block = artwork.automated_block_reason == 'high_similarity'
        if artwork.automated_block_reason and not (legacy_ai_block or legacy_similarity_block):
            return Response({'error': 'Automatically blocked submissions are read-only evidence and cannot be approved or changed.'}, status=409)

        # Similarity is automatic evidence, not an authorship verdict. The final
        # moderator decision replaces the old per-match copy classification.
        review_note = str(request.data.get('review_note') or '').strip()
        if review_status == Artwork.Status.APPROVED and artwork.similarity_matches.exists() and len(review_note) < 20:
            return Response({'error': 'Explain the ownership or permission evidence reviewed before approving this similarity match (at least 20 characters).'}, status=400)

        legacy_block = legacy_similarity_block or legacy_ai_block
        if legacy_block and review_status == Artwork.Status.APPROVED and artwork.end_time and artwork.end_time <= timezone.now() and ('AUCTION' in str(artwork.sale_type).upper() or 'AUCTION' in str(artwork.category).upper()):
            return Response({'error': 'This previously blocked auction has expired. The artist must submit an updated auction schedule before approval.'}, status=409)

        previous_status = artwork.status
        # Similarity auto-declines can be reconsidered with documented evidence.
        if legacy_similarity_block:
            artwork.automated_block_reason = ''
        if review_status == Artwork.Status.APPROVED:
            screening = artwork.ai_screening or {}
            if legacy_ai_block:
                artwork.automated_block_reason = ''
                artwork.ai_screening = screening = {**screening, 'status': 'review_required'}
            if screening.get('status') == 'review_required' and screening.get('review_status') != 'cleared':
                artwork.ai_screening = {**screening, 'review_status': 'approved_with_label'}
        artwork.status = review_status
        artwork.decline_reason = (
            reason if review_status == Artwork.Status.DECLINED else ""
        )
        artwork.save(update_fields=["status", "decline_reason", "automated_block_reason", "ai_screening", "updated_at"])

        # Blockchain is proof of the approved artwork only. A node failure must
        # never undo a valid moderation decision; it is recorded for retry.
        blockchain_result = None
        if review_status == Artwork.Status.APPROVED and artwork.sha256_hash:
            from blockchain.provenance import ensure_artwork
            ensure_artwork(artwork)
            from django.conf import settings
            from django.utils import timezone
            from blockchain.models import BlockchainTransaction
            from blockchain.service import BlockchainError, register_artwork

            existing_proof = artwork.blockchain_transactions.filter(
                operation="artwork_registration", status=BlockchainTransaction.Status.CONFIRMED
            ).exists()
            if not existing_proof:
                proof = BlockchainTransaction.objects.create(
                    artwork=artwork,
                    network=settings.BLOCKCHAIN_NETWORK,
                    operation="artwork_registration",
                )
                try:
                    result = register_artwork(artwork.id, artwork.sha256_hash)
                    proof.transaction_hash = result["transaction_hash"]
                    proof.block_number = result["block_number"]
                    proof.status = BlockchainTransaction.Status.CONFIRMED
                    proof.confirmed_at = timezone.now()
                    proof.save()
                    blockchain_result = {"status": "confirmed", **result}
                except BlockchainError as error:
                    from blockchain.proofs import _save_failed
                    _save_failed(proof, error)
                    blockchain_result = {"status": "failed", "error": str(error)}

        # Live auction upon approval
        if review_status == Artwork.Status.APPROVED:
            from datetime import timedelta
            from django.utils import timezone
            from auctions.models import AuctionListing

            category_str = str(getattr(artwork, "category", "")).upper()
            sale_type = str(getattr(artwork, "sale_type", "")).upper()

            is_auction = artwork.sale_type != Artwork.PORTFOLIO_ONLY and ("AUCTION" in sale_type or "AUCTION" in category_str)
            is_physical = "PHYSICAL" in category_str or getattr(artwork, "art_type", "") == "physical"

            if is_auction:
                starting_price = float(artwork.price)
                now = timezone.now()

                # Artist choice for auc if chosen
                start_time = getattr(artwork, "starting_time", None) or now
                end_time = getattr(artwork, "end_time", None) or (start_time + timedelta(days=3))
                increment = getattr(artwork, "bid_increment", None) or 100.00

                initial_status = "ACTIVE" if start_time <= now else "SCHEDULED"

                auction, created = AuctionListing.objects.get_or_create(
                    artwork=artwork,
                    defaults={
                        "artist": artwork.artist,
                        "starting_bid": starting_price,
                        "current_bid": starting_price,
                        "bid_increment": float(increment),
                        "start_time": start_time,
                        "end_time": end_time,
                        "status": initial_status,
                        "is_physical": is_physical,
                    },
                )
                # Restore eligible unpublished auction requests from older moderation holds.
                if not created and (auction.status == "PENDING_APPROVAL" or (legacy_block and auction.status == "CANCELLED" and not auction.bids.exists())):
                    auction.status = initial_status
                    auction.start_time = start_time
                    auction.end_time = end_time
                    auction.save(update_fields=["status", "start_time", "end_time"])
        ArtworkReviewLog.objects.create(
            artwork=artwork,
            actor=moderator,
            action=review_status,
            previous_status=previous_status,
            new_status=review_status,
            reason=(review_note[:500] if review_status == Artwork.Status.APPROVED else reason),
        )

        message = (
            "Your artwork has been approved and is now visible to buyers."
            if review_status == Artwork.Status.APPROVED
            else f"Your artwork was declined. Reason: {reason}"
        )

        # Local import avoids a circular import between artworks and notifications
        from notifications.models import UserNotification

        UserNotification.objects.create(
            user=artwork.artist,
            artwork=artwork,
            title=f"Artwork {review_status}",
            message=message,
        )

        if previous_status == Artwork.Status.DECLINED:
            outcome = "Your appeal was accepted. " if review_status == Artwork.Status.APPROVED else "Your appeal was declined. "
            resolve_artwork_appeals(artwork, moderator, outcome + message)

        response_data = ArtworkSerializer(artwork, context={"include_similarity": True}).data
        if blockchain_result is not None:
            response_data["blockchain"] = blockchain_result
        return Response(response_data)


class ArtworkSimilarityReviewView(AuthenticatedAPIView):
    permission_classes = [IsCreativeModerator]

    @transaction.atomic
    def patch(self, request, match_id):
        review_status = request.data.get("review_status")
        if review_status not in {
            ArtworkSimilarityMatch.ReviewStatus.CONFIRMED_COPY,
            ArtworkSimilarityMatch.ReviewStatus.NOT_A_COPY,
        }:
            return Response({"error": "review_status must be confirmed_copy or not_a_copy."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            match = ArtworkSimilarityMatch.objects.select_related('artwork').get(id=match_id)
        except ArtworkSimilarityMatch.DoesNotExist:
            return Response({"error": "Similarity match not found."}, status=status.HTTP_404_NOT_FOUND)
        artwork = Artwork.objects.select_for_update().get(pk=match.artwork_id)
        if artwork.automated_block_reason:
            return Response({'error': 'Automatically blocked similarity evidence is read-only.'}, status=409)
        match.review_status = review_status
        match.review_note = (request.data.get("review_note") or "").strip()[:500]
        match.reviewed_by = self.get_request_user(request)
        match.reviewed_at = timezone.now()
        match.save(update_fields=["review_status", "review_note", "reviewed_by", "reviewed_at"])
        return Response({"id": match.id, "review_status": match.review_status})


def _create_similarity_matches(artwork):
    """Save only high-confidence candidates for moderator review.

    This runs synchronously for the project-scale catalogue. Move it to a job
    queue before the catalogue becomes large.
    """
    from .matching import prepare_image, compare_images, strong_copy_evidence
    prepared = prepare_image(artwork.image_data)
    references = Artwork.objects.filter(status=Artwork.Status.APPROVED, automated_block_reason='').exclude(id=artwork.id)
    for reference in references.iterator():
        try:
            result = compare_images(prepared, prepare_image(reference.image_data))
        except (ValueError, OSError):
            continue
        # Keep the policy calculation in this module for screening integrations.
        confidence = similarity_confidence(result['phash_distance'], result['dhash_distance'],
                                          result['feature_match_score'], result['edge_hash_distance'])
        result['confidence_score'] = confidence
        strong = strong_copy_evidence(result, settings.ARTWORK_AUTO_SIMILARITY_THRESHOLD)
        if result['review_worthy'] or confidence >= settings.ARTWORK_AUTO_SIMILARITY_THRESHOLD:
            blocked = bool(settings.ARTWORK_SIMILARITY_AUTO_BLOCK_ENABLED and strong)
            ArtworkSimilarityMatch.objects.get_or_create(artwork=artwork, reference_artwork=reference, defaults={
                'phash_distance': result['phash_distance'], 'dhash_distance': result['dhash_distance'],
                'edge_hash_distance': result['edge_hash_distance'], 'feature_match_score': result['feature_match_score'],
                'color_similarity_score': calculate_color_similarity_score(artwork.image_data, reference.image_data),
                'confidence_score': confidence,
                'match_evidence': {**result, 'strong_copy_evidence': strong,
                                   'policy_threshold': settings.ARTWORK_AUTO_SIMILARITY_THRESHOLD,
                                   'auto_block_enabled': settings.ARTWORK_SIMILARITY_AUTO_BLOCK_ENABLED},
                'review_status': ArtworkSimilarityMatch.ReviewStatus.AUTO_BLOCKED if blocked else ArtworkSimilarityMatch.ReviewStatus.PENDING,
                'review_note': 'Suspected duplicate: geometric verification and multiple signals agree.' if blocked else 'Automatic similarity evidence; authorship and permission require moderator review.',
            })
            if blocked:
                artwork.automated_block_reason = 'high_similarity'


class ArtworkImageScreenView(AuthenticatedAPIView):
    permission_classes = [IsArtist]

    def get(self, request):
        try:
            response = Response(screening_configuration())
            response['Cache-Control'] = 'private, no-store'
            return response
        except DetectorUnavailable as error:
            return Response({'error': str(error), 'code': getattr(error, 'code', 'screening_unavailable')}, status=503)

    def post(self, request):
        gallery = request.data.get('additional_images', [])
        if not isinstance(gallery, list) or len(gallery) > 3:
            return Response({'error': 'Upload up to three additional artwork images.'}, status=400)
        try:
            result = screen_upload(request.data.get('image_data', ''), gallery)
        except ScreeningPending:
            response = Response({'status': 'processing', 'retry_after': 2}, status=202)
            response['Cache-Control'] = 'private, no-store'
            response['Retry-After'] = '2'
            return response
        except (ValueError, TypeError):
            return Response({'error': 'The uploaded image could not be processed.'}, status=400)
        except DetectorUnavailable as error:
            return Response({'error': str(error), 'code': getattr(error, 'code', 'screening_unavailable')}, status=503)
        response = Response(result)
        response['Cache-Control'] = 'private, no-store'
        return response


class ArtworkAIReviewView(AuthenticatedAPIView):
    permission_classes = [IsCreativeModerator]

    @transaction.atomic
    def patch(self, request, artwork_id):
        artwork = Artwork.objects.select_for_update().filter(pk=artwork_id).first()
        if not artwork:
            return Response({'error': 'Artwork not found.'}, status=404)
        if artwork.automated_block_reason and artwork.automated_block_reason != 'high_similarity':
            return Response({'error': 'Automatically blocked submissions are read-only.'}, status=409)
        note = request.data.get('note', '')
        if not isinstance(note, str) or not 20 <= len(note.strip()) <= 1000:
            return Response({'error': 'Describe the process evidence reviewed in 20–1,000 characters.'}, status=400)
        if artwork.ai_screening.get('status') != 'review_required' or artwork.ai_screening.get('review_status') == 'cleared':
            return Response({'error': 'No unresolved AI flag exists for this artwork.'}, status=409)
        artwork.ai_screening = {**artwork.ai_screening, 'review_status': 'cleared',
                                'review_note': note.strip(), 'reviewed_by': self.get_request_user(request).pk,
                                'reviewed_at': timezone.now().isoformat()}
        artwork.save(update_fields=['ai_screening', 'updated_at'])
        ArtworkReviewLog.objects.create(artwork=artwork, actor=self.get_request_user(request), action='ai_flag_cleared', previous_status=artwork.status, new_status=artwork.status, reason=note.strip()[:500])
        return Response(ArtworkSerializer(artwork, context={'include_similarity': True}).data)
