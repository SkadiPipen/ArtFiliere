from django.urls import path
from .featured import FeaturedArtworkView

from .views import ArtworkView, ArtworkTagSuggestionView, ArtworkReviewView, ArtworkReviewsView, ArtworkSimilarityReviewView, AuctionAgreementDefaultsView, AuctionAgreementPreviewView
from .views import ArtworkImageScreenView, ArtworkAIReviewView, ArtworkRepostView, ArtworkTakedownView

urlpatterns = [
    path('artworks/featured/', FeaturedArtworkView.as_view(), name='featured_artworks'),
    path('artworks/', ArtworkView.as_view(), name='artworks'),
    path('artworks/<int:artwork_id>/', ArtworkView.as_view(), name='artwork_detail'),
    path('artworks/<int:artwork_id>/reviews/', ArtworkReviewsView.as_view(), name='artwork_reviews'),
    path('artworks/suggest-tags/', ArtworkTagSuggestionView.as_view(), name='artwork_tag_suggestions'),
    path('artworks/screen-image/', ArtworkImageScreenView.as_view(), name='artwork_image_screen'),
    path('artworks/<int:artwork_id>/ai-review/', ArtworkAIReviewView.as_view(), name='artwork_ai_review'),
    path('artworks/auction-agreement-defaults/', AuctionAgreementDefaultsView.as_view(), name='auction_agreement_defaults'),
    path('artworks/auction-agreement-preview/', AuctionAgreementPreviewView.as_view()),
    path('artworks/<int:artwork_id>/review/', ArtworkReviewView.as_view(), name='review_artwork'),
    path('artworks/<int:artwork_id>/takedown/', ArtworkTakedownView.as_view(), name='artwork_takedown'),
    path('artworks/<int:artwork_id>/repost/', ArtworkRepostView.as_view(), name='artwork_repost'),
    path('artwork-similarity/<int:match_id>/review/', ArtworkSimilarityReviewView.as_view(), name='review_artwork_similarity'),
]
