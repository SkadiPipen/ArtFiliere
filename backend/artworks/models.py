from django.db import models

from users.models import User


class Artwork(models.Model):
    PORTFOLIO_ONLY = 'Portfolio Only'
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        DECLINED = "declined", "Declined"
        REMOVED = "removed", "Taken down"

    artist = models.ForeignKey(User, on_delete=models.CASCADE, related_name="artworks")
    title = models.CharField(max_length=200)
    description = models.TextField()
    category = models.CharField(max_length=100)
    categories = models.JSONField(default=list, blank=True)
    # Final listing tags are deliberately separate from the display category.
    # This lets artists review AI suggestions without making the category field
    # an unstructured mix of type, category, and keywords.
    tags = models.JSONField(default=list, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    hours = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    material_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    art_type = models.CharField(max_length=10, default="digital")
    physical_format = models.CharField(max_length=20, default='original', choices=[
        ('original', 'Original artwork'), ('print', 'Print / reproduction'),
        ('limited_edition', 'Limited-edition print')])
    stock_quantity = models.PositiveIntegerField(default=1)
    edition_size = models.PositiveIntegerField(null=True, blank=True)
    medium = models.CharField(max_length=120, blank=True, default='')
    dimensions = models.CharField(max_length=120, blank=True, default='')
    image_data = models.TextField()
    additional_images = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    decline_reason = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # auction
    sale_type = models.CharField(max_length=50, default='DIRECT')
    bid_increment = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, default=100.00)
    starting_time = models.DateTimeField(null=True, blank=True)
    end_time = models.DateTimeField(null=True, blank=True)

    sha256_hash = models.CharField(
        max_length=64,
        unique=True,
        blank=True,
        null=True,
        help_text="SHA-256 hex digest of the uploaded image, for exact-duplicate detection.",
    )

    perceptual_hash = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        help_text="Perceptual hash used for visually similar image detection.",
    )
    difference_hash = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        help_text="Difference hash used alongside pHash for visual similarity detection.",
    )
    edge_hash = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        help_text="Edge-only perceptual hash used to detect recoloured copies.",
    )
    ai_screening = models.JSONField(default=dict, blank=True)
    automated_block_reason = models.CharField(max_length=30, blank=True, default='')

    class Meta:
        db_table = "artwork"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(stock_quantity__gte=1, stock_quantity__lte=99999), name='artwork_stock_range'),
            models.CheckConstraint(condition=~models.Q(physical_format='original') | models.Q(stock_quantity=1, edition_size__isnull=True), name='original_single_copy'),
            models.CheckConstraint(condition=(models.Q(physical_format='limited_edition', edition_size__gte=models.F('stock_quantity'), edition_size__lte=99999)
                & models.Q(edition_size__isnull=False)) | (models.Q(physical_format__in=['original', 'print'], edition_size__isnull=True)), name='physical_edition_size'),
        ]

    @property
    def is_ai_generated(self):
        screening = self.ai_screening or {}
        return (self.status == self.Status.APPROVED
                and screening.get('status') == 'review_required')

    def __str__(self):
        return self.title


def takedown_reason(artwork):
    if artwork.status != Artwork.Status.REMOVED:
        return None
    return artwork.review_logs.filter(action='takedown').order_by('-created_at', '-pk').values_list('reason', flat=True).first()


class ArtworkReviewLog(models.Model):
    artwork = models.ForeignKey(Artwork, on_delete=models.CASCADE, related_name="review_logs")
    actor = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="artwork_review_logs"
    )
    action = models.CharField(max_length=20)
    previous_status = models.CharField(max_length=20, blank=True, default="")
    new_status = models.CharField(max_length=20, blank=True, default="")
    reason = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "artwork_review_log"
        ordering = ["-created_at"]


class ArtworkAIScan(models.Model):
    """Private provider job state; never expose its queryable UUID to clients."""
    cache_key = models.CharField(max_length=64, primary_key=True)
    state = models.CharField(max_length=16, default='new')
    job_id = models.CharField(max_length=64, blank=True, default='')
    result = models.JSONField(default=dict, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "artwork_ai_scan"


class ArtworkSimilarityMatch(models.Model):
    """A reviewable visual-similarity finding, not a plagiarism verdict."""

    class ReviewStatus(models.TextChoices):
        PENDING = "pending", "Pending review"
        CONFIRMED_COPY = "confirmed_copy", "Confirmed copy"
        NOT_A_COPY = "not_a_copy", "Not a copy"
        AUTO_BLOCKED = "auto_blocked", "Automatically blocked similarity"

    artwork = models.ForeignKey(Artwork, on_delete=models.CASCADE, related_name="similarity_matches")
    reference_artwork = models.ForeignKey(Artwork, on_delete=models.CASCADE, related_name="referenced_by_similarity_matches")
    phash_distance = models.PositiveSmallIntegerField()
    dhash_distance = models.PositiveSmallIntegerField()
    edge_hash_distance = models.PositiveSmallIntegerField(default=64)
    match_evidence = models.JSONField(default=dict, blank=True)
    feature_match_score = models.FloatField(default=0)
    color_similarity_score = models.FloatField(default=0)
    confidence_score = models.FloatField()
    review_status = models.CharField(max_length=20, choices=ReviewStatus.choices, default=ReviewStatus.PENDING)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_similarity_matches")
    review_note = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "artwork_similarity_match"
        ordering = ["-confidence_score", "-created_at"]
        constraints = [models.UniqueConstraint(fields=["artwork", "reference_artwork"], name="unique_artwork_similarity_match")]
