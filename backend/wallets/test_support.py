from unittest.mock import patch
import base64
from io import BytesIO
from PIL import Image
from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory
from artworks.models import Artwork
from auctions.models import AuctionListing, Bid
from commissions.models import CommissionRequest
from users.models import User
from .models import PaymentSession, SupportTicket
from .support import SupportView


class SupportTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        def user(name, role):
            return User.objects.create(username=name, firebase_uid=name, email=f'{name}@example.com', role=role)
        self.buyer = user('buyer', 'buyer')
        self.other = user('other', 'buyer')
        self.artist = user('artist', 'artist')
        self.support = user('support', 'customer_support')
        self.admin = user('admin', 'platform_admin')
        self.art = Artwork.objects.create(artist=self.artist, title='Artwork', price=100, status='approved', art_type='physical', image_data='')
        self.payment = PaymentSession.objects.create(reference_id='support-test', buyer=self.buyer, artist=self.artist, artwork=self.art, gross_amount=110, platform_fee=10, artist_amount=100, status='paid')

    def call(self, user, method='get', data=None, **kwargs):
        request = getattr(self.factory, method)('/', data or {}, format='json')
        with patch('authentication.views.AuthenticatedAPIView.get_request_user', return_value=user):
            return SupportView.as_view()(request, **kwargs)

    def report(self, user=None, **changes):
        data = dict(concern='missing_parcel', reference_id=self.payment.pk, details='The parcel has not arrived.')
        data.update(changes)
        return self.call(user or self.buyer, 'post', data)

    def test_authentication_and_artist_only_catalog_and_create(self):
        self.assertEqual(self.call(None, action='catalog').status_code, 403)
        result = self.call(self.buyer, action='catalog')
        self.assertFalse(any(c['artist_only'] for c in result.data['concerns']))
        self.assertNotIn('Artist Support', [c['category'] for c in result.data['concerns']])
        self.assertEqual(next(c['category'] for c in result.data['concerns'] if c['id'] == 'plagiarism'), 'Orders & Artwork')
        self.assertEqual(self.report(concern='verification', reference_id=self.art.pk).status_code, 403)
        artist = self.call(self.artist, action='catalog')
        self.assertTrue(any(c['id'] == 'verification' for c in artist.data['concerns']))

    def test_payment_ownership_and_reference_required(self):
        self.assertEqual(self.report(self.other).status_code, 400)
        self.assertEqual(self.report(reference_id=None).status_code, 400)
        self.assertEqual(self.report().status_code, 201)
        self.assertEqual(self.report(self.artist).status_code, 201)
        rows = self.call(self.other, data={'concern': 'missing_parcel'}, action='references')
        self.assertEqual(rows.data['results'], [])

    def test_delivery_and_download_filter_type(self):
        self.assertEqual(self.report(concern='download').status_code, 400)
        self.art.art_type = 'digital'; self.art.save()
        self.assertEqual(self.report().status_code, 400)
        self.assertEqual(self.report(concern='download').status_code, 201)

    def test_private_ticket_and_replies_are_scoped(self):
        ticket_id = self.report().data['id']
        self.assertEqual(self.call(self.other, ticket_id=ticket_id).status_code, 404)
        self.assertEqual(self.call(self.other, 'post', {'message': 'Access test'}, ticket_id=ticket_id).status_code, 404)
        self.assertEqual(self.call(self.other).data['results'], [])
        self.assertEqual(self.call(self.other, data={'moderator': '1'}).status_code, 403)
        self.assertEqual(len(self.call(self.support, data={'moderator': '1'}).data['results']), 1)

    def test_admin_reply_status_and_customer_reopening(self):
        pk = self.report().data['id']
        self.assertEqual(self.call(self.support, 'patch', {'action': 'claim'}, ticket_id=pk).status_code, 200)
        denied = self.call(self.buyer, 'patch', {'status': 'resolved'}, ticket_id=pk)
        self.assertEqual(denied.status_code, 403)
        reply = self.call(self.support, 'post', {'message': 'Please confirm your delivery details.'}, ticket_id=pk)
        self.assertEqual(reply.data['status'], 'awaiting_customer')
        self.assertTrue(reply.data['replies'][0]['is_staff'])
        self.assertEqual(self.call(self.support, 'patch', {'status': 'invalid'}, ticket_id=pk).status_code, 400)
        self.call(self.support, 'patch', {'status': 'resolved'}, ticket_id=pk)
        reply = self.call(self.buyer, 'post', {'message': 'The parcel is still missing.'}, ticket_id=pk)
        self.assertEqual(reply.data['status'], 'open')
        self.assertFalse(reply.data['replies'][-1]['is_staff'])
        self.assertEqual(self.call(self.buyer, 'post', {'message': ' '}, ticket_id=pk).status_code, 400)

    def test_artwork_followup_and_plagiarism_evidence(self):
        self.assertEqual(self.report(self.artist, concern='verification', reference_id=self.art.pk).status_code, 201)
        self.art.artist = self.other; self.art.status = 'pending'; self.art.save()
        self.assertEqual(self.report(self.artist, concern='verification', reference_id=self.art.pk).status_code, 400)
        self.assertEqual(self.report(self.artist, concern='plagiarism', reference_id=self.art.pk, evidence='Original source').status_code, 400)
        self.art.status = 'approved'; self.art.save()
        self.assertEqual(self.report(self.artist, concern='plagiarism', reference_id=self.art.pk).status_code, 400)
        self.assertEqual(self.report(self.artist, concern='plagiarism', reference_id=self.art.pk, evidence='Original source and publication date').status_code, 201)
        buffer = BytesIO()
        Image.new('RGB', (4, 4), 'red').save(buffer, 'PNG')
        image = 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()
        self.assertEqual(self.report(self.artist, concern='plagiarism', reference_id=self.art.pk, image_data=image).status_code, 201)
        result = self.report(self.artist, concern='plagiarism', reference_id=self.art.pk, evidence_images=[image, image])
        self.assertEqual(result.status_code, 201)
        self.assertEqual(self.call(self.artist, ticket_id=result.data['id']).data['evidence_images'], [image, image])
        self.assertEqual(self.call(self.other, ticket_id=result.data['id']).status_code, 404)
        self.assertEqual(self.report(self.artist, concern='plagiarism', reference_id=self.art.pk, evidence='https://example.com/art', image_data=image).status_code, 201)

    def test_general_report_and_invalid_photo(self):
        self.assertEqual(self.report(concern='account', reference_id=None).status_code, 201)
        self.assertEqual(self.report(concern='account').status_code, 400)
        self.assertEqual(self.report(image_data='data:image/png;base64,bm90YW5pbWFnZQ==').status_code, 400)
        self.assertEqual(self.report(concern='unknown').status_code, 400)
        self.assertEqual(self.report(details='short').status_code, 400)

    def test_valid_photo_is_saved_privately_on_ticket(self):
        buffer = BytesIO()
        Image.new('RGB', (4, 4), 'red').save(buffer, 'PNG')
        photo = 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()
        report = self.report(image_data=photo)
        self.assertEqual(report.status_code, 201)
        self.assertEqual(report.data['image_data'], photo)
        self.assertNotIn('image_data', self.call(self.buyer).data['results'][0])
        self.assertEqual(self.call(self.other, ticket_id=report.data['id']).status_code, 404)

    def test_commission_participants_and_auction_access(self):
        commission = CommissionRequest.objects.create(buyer=self.buyer, artist=self.artist, title='Custom work', deadline=timezone.now()+timedelta(days=10))
        self.assertEqual(self.report(concern='commission_scope', reference_id=commission.pk).status_code, 201)
        self.assertEqual(self.report(self.other, concern='commission_scope', reference_id=commission.pk).status_code, 400)
        auction = AuctionListing.objects.create(artist=self.artist, artwork=self.art, starting_bid=100, current_bid=100, end_time=timezone.now()+timedelta(days=1))
        self.assertEqual(self.report(concern='bidding', reference_id=auction.pk).status_code, 201)
        self.assertEqual(self.report(concern='auction_checkout', reference_id=auction.pk).status_code, 400)
        Bid.objects.create(auction=auction, bidder=self.buyer, amount=100)
        self.assertEqual(self.report(concern='auction_checkout', reference_id=auction.pk).status_code, 201)

    def test_report_does_not_move_money(self):
        self.assertEqual(self.report(concern='refund_request').status_code, 201)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'paid')
        self.assertEqual(self.payment.ledger_entries.count(), 0)

    def test_reference_search_and_pagination(self):
        for n in range(22):
            self.report(concern='account', reference_id=None, details=f'Account issue number {n}')
        page = self.call(self.buyer)
        self.assertEqual(len(page.data['results']), 20)
        self.assertEqual(page.data['next_offset'], 20)
        self.assertEqual(len(self.call(self.buyer, data={'offset': 20}).data['results']), 2)
        self.assertEqual(self.call(self.buyer, data={'offset': 'bad'}).status_code, 400)
        data = self.call(self.buyer, data={'concern': 'missing_parcel', 'q': str(self.payment.pk)}, action='references').data
        self.assertEqual(data['results'][0]['id'], self.payment.pk)

    def test_exclusive_claim_and_confirmed_transfer(self):
        colleague = User.objects.create(username='colleague', firebase_uid='colleague', email='colleague@example.com', role='customer_support')
        pk = self.report().data['id']
        def action(user, name, **extra):
            return self.call(user, 'patch', dict(action=name, **extra), ticket_id=pk)
        self.assertEqual(self.call(self.support, 'post', {'message': 'Before accepting'}, ticket_id=pk).status_code, 403)
        self.assertEqual(action(self.buyer, 'claim').status_code, 403)
        self.assertEqual(action(self.support, 'claim').status_code, 200)
        self.assertEqual(action(colleague, 'claim').status_code, 409)
        self.assertEqual(self.call(colleague, data={'moderator': '1'}).data['results'], [])
        self.assertEqual(len(self.call(self.support, data={'moderator': '1', 'queue': 'mine'}).data['results']), 1)
        self.assertEqual(action(colleague, 'transfer', target_id=self.support.pk).status_code, 403)
        self.assertEqual(action(self.support, 'transfer', target_id=self.buyer.pk).status_code, 404)
        self.assertEqual(action(self.support, 'transfer', target_id=colleague.pk).status_code, 200)
        self.assertEqual(len(self.call(colleague, data={'moderator': '1', 'queue': 'transfers'}).data['results']), 1)
        self.assertEqual(self.call(colleague, 'post', {'message': 'Not accepted yet'}, ticket_id=pk).status_code, 403)
        self.assertEqual(action(self.support, 'accept_transfer').status_code, 409)
        self.assertEqual(action(colleague, 'accept_transfer').data['assigned_to_id'], colleague.pk)
        self.assertEqual(action(colleague, 'accept_transfer').status_code, 409)
        self.assertEqual(self.call(self.support, 'post', {'message': 'Previous owner'}, ticket_id=pk).status_code, 403)
        self.assertEqual(self.call(colleague, 'post', {'message': 'I can help now'}, ticket_id=pk).status_code, 201)
        self.assertEqual(self.call(self.buyer, ticket_id=pk).data['replies'][-1]['message'], 'I can help now')
        self.assertEqual(self.call(self.support, 'patch', {'status': 'closed'}, ticket_id=pk).status_code, 403)

    def test_transfer_decline_cancel_and_close(self):
        colleague = User.objects.create(username='colleague', firebase_uid='colleague', email='colleague@example.com', role='customer_support')
        pk = self.report().data['id']
        def action(user, name, **extra):
            return self.call(user, 'patch', dict(action=name, **extra), ticket_id=pk)
        action(self.support, 'claim')
        for decision, actor in [('decline_transfer', colleague), ('cancel_transfer', self.support)]:
            action(self.support, 'transfer', target_id=colleague.pk)
            result = action(actor, decision)
            self.assertEqual(result.data['assigned_to_id'], self.support.pk)
            self.assertIsNone(result.data['transfer_to_id'])
        action(self.support, 'transfer', target_id=colleague.pk)
        self.call(self.support, 'patch', {'status': 'resolved'}, ticket_id=pk)
        self.assertEqual(action(colleague, 'accept_transfer').status_code, 409)
        colleague.is_banned = True; colleague.save()
        self.call(self.support, 'patch', {'status': 'open'}, ticket_id=pk)
        self.assertEqual(action(self.support, 'transfer', target_id=colleague.pk).status_code, 400)

    def test_appeals_require_rejected_artwork_owned_by_an_artist(self):
        self.assertEqual(self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk).status_code, 400)
        self.art.status = 'pending'; self.art.save()
        self.assertEqual(self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk).status_code, 400)
        self.art.status = 'declined'; self.art.decline_reason = 'Ownership unclear'; self.art.save()
        self.assertEqual(self.report(self.buyer, concern='rejected_artwork', reference_id=self.art.pk).status_code, 403)
        other_artist = User.objects.create(username='artist2', firebase_uid='artist2', email='artist2@example.com', role='artist')
        self.assertEqual(self.report(other_artist, concern='rejected_artwork', reference_id=self.art.pk).status_code, 400)
        rows = self.call(self.artist, data={'concern': 'rejected_artwork', 'reference_id': self.art.pk}, action='references').data['results']
        self.assertEqual(rows[0]['decline_reason'], 'Ownership unclear')
        self.assertEqual(self.call(other_artist, data={'concern': 'rejected_artwork'}, action='references').data['results'], [])
        self.assertEqual(self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk, details='short').status_code, 400)
        self.assertEqual(self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk, evidence='Original source URL').status_code, 201)

    def test_one_active_appeal_and_scoped_followup(self):
        self.art.status = 'declined'; self.art.save()
        created = self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk)
        self.assertEqual(created.status_code, 201)
        pk = created.data['id']
        for active_status in ('open', 'in_progress', 'awaiting_customer'):
            SupportTicket.objects.filter(pk=pk).update(status=active_status)
            duplicate = self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk)
            self.assertEqual(duplicate.status_code, 409)
            self.assertEqual(duplicate.data['ticket_id'], pk)
        query = {'concern': 'rejected_artwork', 'artwork_id': self.art.pk, 'active': '1'}
        self.assertEqual(self.call(self.artist, data=query).data['results'][0]['id'], pk)
        self.assertEqual(self.call(self.other, ticket_id=pk).status_code, 404)
        SupportTicket.objects.filter(pk=pk).update(status='resolved')
        self.assertEqual(self.call(self.artist, data=query).data['results'], [])
        self.assertEqual(self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk).status_code, 201)
        self.art.status = 'approved'; self.art.save()
        self.assertEqual(self.call(self.artist, data={'concern': 'rejected_artwork'}, action='references').data['results'], [])

    def test_takedown_appeal_resolves_when_artwork_is_reposted(self):
        from artworks.views import ArtworkRepostView, ArtworkTakedownView

        reason = 'The listing needs proof of permission.'
        with patch('authentication.views.AuthenticatedAPIView.get_request_user', return_value=self.admin):
            response = ArtworkTakedownView.as_view()(
                self.factory.post('/', {'reason': reason}, format='json'), artwork_id=self.art.pk)
        self.assertEqual(response.status_code, 200)

        data = {'concern': 'rejected_artwork', 'reference_id': self.art.pk}
        rows = self.call(self.artist, data=data, action='references').data['results']
        self.assertEqual(rows[0]['takedown_reason'], reason)
        response = self.report(self.artist, **data)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.report(self.artist, **data).status_code, 409)
        self.assertEqual(self.call(self.other, ticket_id=response.data['id']).status_code, 404)

        with patch('authentication.views.AuthenticatedAPIView.get_request_user', return_value=self.admin):
            restored = ArtworkRepostView.as_view()(self.factory.post('/'), artwork_id=self.art.pk)
        self.assertEqual(restored.status_code, 200)
        ticket = self.call(self.artist, ticket_id=response.data['id']).data
        self.assertEqual(ticket['status'], 'resolved')
        self.assertIn('Your artwork post has been restored.', ticket['replies'][-1]['message'])

    def review_appealed_artwork(self, user, **values):
        from artworks.views import ArtworkReviewView
        request = self.factory.patch('/', values, format='json')
        with patch('authentication.views.AuthenticatedAPIView.get_request_user', return_value=user):
            return ArtworkReviewView.as_view()(request, artwork_id=self.art.pk)

    def test_moderator_approval_resolves_appeal_and_notifies_artist(self):
        from artworks.models import ArtworkReviewLog
        from notifications.models import UserNotification
        creative = User.objects.create(username='creative_appeal', firebase_uid='creative_appeal', email='creative_appeal@example.com', role='creative_moderator')
        self.art.status = 'declined'; self.art.decline_reason = 'Please prove ownership'; self.art.save()
        appeal = self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk).data['id']
        self.assertEqual(self.review_appealed_artwork(self.artist, status='approved').status_code, 403)
        self.assertEqual(self.review_appealed_artwork(self.support, status='approved').status_code, 403)
        result = self.review_appealed_artwork(creative, status='approved')
        self.assertEqual(result.status_code, 200)
        self.art.refresh_from_db()
        self.assertEqual(self.art.status, 'approved')
        self.assertEqual(self.art.decline_reason, '')
        ticket = SupportTicket.objects.get(pk=appeal)
        self.assertEqual(ticket.status, 'resolved')
        self.assertIn('appeal was accepted', ticket.replies.get().message)
        self.assertEqual(ticket.replies.get().sender, creative)
        self.assertTrue(UserNotification.objects.filter(user=self.artist, artwork=self.art, title='Artwork approved').exists())
        self.assertTrue(ArtworkReviewLog.objects.filter(artwork=self.art, previous_status='declined', new_status='approved', actor=creative).exists())

    def test_upheld_rejection_resolves_appeal_with_feedback(self):
        creative = User.objects.create(username='creative_appeal', firebase_uid='creative_appeal', email='creative_appeal@example.com', role='creative_moderator')
        self.art.status = 'declined'; self.art.save()
        appeal = self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk).data['id']
        self.assertEqual(self.review_appealed_artwork(creative, status='declined').status_code, 400)
        result = self.review_appealed_artwork(creative, status='declined', decline_reason='Ownership evidence remains insufficient.')
        self.assertEqual(result.status_code, 200)
        ticket = SupportTicket.objects.get(pk=appeal)
        self.assertEqual(ticket.status, 'resolved')
        self.assertIn('Ownership evidence remains insufficient.', ticket.replies.get().message)
        self.art.refresh_from_db()
        self.assertEqual(self.art.status, 'declined')

    def test_appeal_cannot_bypass_similarity_review(self):
        from artworks.models import ArtworkSimilarityMatch
        creative = User.objects.create(username='creative_appeal', firebase_uid='creative_appeal', email='creative_appeal@example.com', role='creative_moderator')
        reference = Artwork.objects.create(artist=self.artist, title='Original', price=100)
        self.art.status = 'declined'; self.art.save()
        appeal = self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk).data['id']
        match = ArtworkSimilarityMatch.objects.create(artwork=self.art, reference_artwork=reference, phash_distance=0, dhash_distance=0, confidence_score=1)
        for match_status in ('pending', 'confirmed_copy'):
            match.review_status = match_status; match.save()
            self.assertEqual(self.review_appealed_artwork(creative, status='approved').status_code, 409)
            self.assertEqual(SupportTicket.objects.get(pk=appeal).status, 'open')
        match.review_status = 'not_a_copy'; match.save()
        self.assertEqual(self.review_appealed_artwork(creative, status='approved').status_code, 200)

    def test_safety_report_requires_and_links_exact_username(self):
        for concern in ('suspicious', 'harassment'):
            self.assertEqual(self.report(concern=concern, reference_id=None).status_code, 400)
            self.assertEqual(self.report(concern=concern, reference_id=None, reported_username='unknown').status_code, 400)
            self.assertEqual(self.report(concern=concern, reference_id=None, reported_username=self.buyer.username).status_code, 400)
            response = self.report(concern=concern, reference_id=None, reported_username=' @ARTIST ')
            self.assertEqual(response.status_code, 201)
            ticket = SupportTicket.objects.get(pk=response.data['id'])
            self.assertEqual(ticket.reported_user_id, self.artist.pk)
            self.assertEqual(ticket.reported_username, 'artist')
            self.assertNotIn('reported_user', response.data)
        self.assertEqual(self.report(reported_username='artist').status_code, 400)

    def test_reported_profile_is_scoped_to_customer_support_and_contains_no_private_data(self):
        pk = self.report(concern='suspicious', reference_id=None, reported_username='artist').data['id']
        response = self.call(self.support, ticket_id=pk, action='reported-profile')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['id'], self.artist.pk)
        self.assertEqual(response.data['artworks'][0]['id'], self.art.pk)
        for key in ('email', 'contact_number', 'firebase_uid', 'date_of_birth', 'address'):
            self.assertNotIn(key, response.data)
        self.assertEqual(self.call(self.buyer, ticket_id=pk, action='reported-profile').status_code, 403)
        self.assertEqual(self.call(self.other, ticket_id=pk, action='reported-profile').status_code, 403)
        self.assertEqual(self.call(self.admin, ticket_id=pk, action='reported-profile').status_code, 403)
        self.assertEqual(self.call(self.support, ticket_id=999999, action='reported-profile').status_code, 404)
        self.artist.username = 'renamed_artist'; self.artist.save(update_fields=['username'])
        response = self.call(self.support, ticket_id=pk, action='reported-profile')
        self.assertEqual(response.data['id'], self.artist.pk)
        self.assertEqual(response.data['username'], 'renamed_artist')
        self.assertEqual(self.call(self.support, ticket_id=pk).data['reported_username'], 'artist')
        buyer_pk = self.report(concern='harassment', reference_id=None, reported_username='other').data['id']
        self.assertEqual(self.call(self.support, ticket_id=buyer_pk, action='reported-profile').data['role'], 'buyer')

    def test_old_reports_remain_readable_without_linked_accounts(self):
        ticket = SupportTicket.objects.create(requester=self.buyer, concern='suspicious', details='Existing legacy report')
        self.assertEqual(self.call(self.buyer, ticket_id=ticket.pk).status_code, 200)
        self.assertEqual(self.call(self.support, ticket_id=ticket.pk, action='reported-profile').status_code, 400)

    def test_account_search_returns_only_matching_usernames_and_avatars(self):
        from types import SimpleNamespace
        from django.core.cache import cache
        cache.clear()
        self.assertEqual(self.call(None, data={'q': 'ar'}, action='accounts').status_code, 403)
        with patch('wallets.support.firebase_auth.get_users') as lookup:
            lookup.return_value = SimpleNamespace(users=[SimpleNamespace(uid='artist', photo_url='https://example.com/artist.jpg')])
            self.assertEqual(self.call(self.buyer, data={'q': 'a'}, action='accounts').data['results'], [])
            lookup.assert_not_called()
            response = self.call(self.buyer, data={'q': ' @ART '}, action='accounts')
            self.assertEqual(response.data['results'], [{'username': 'artist', 'profile_image': 'https://example.com/artist.jpg'}])
            self.call(self.buyer, data={'q': 'art'}, action='accounts')
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(self.call(self.buyer, data={'q': 'buyer'}, action='accounts').data['results'], [])
        cache.clear()

    def test_account_search_is_bounded_and_survives_avatar_failure(self):
        from django.core.cache import cache
        cache.clear()
        for n in range(10):
            User.objects.create(username=f'searchmember{n}', firebase_uid=f'searchmember{n}', email=f'searchmember{n}@example.com')
        with patch('wallets.support.firebase_auth.get_users', side_effect=RuntimeError('Avatar provider unavailable')):
            rows = self.call(self.buyer, data={'q': 'searchmember'}, action='accounts').data['results']
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(row['profile_image'] is None for row in rows))
        self.assertTrue(all(set(row) == {'username', 'profile_image'} for row in rows))
        cache.clear()


    def test_similarity_auto_decline_can_be_appealed_and_reconsidered_with_evidence(self):
        from artworks.models import ArtworkSimilarityMatch, ArtworkReviewLog
        creative = User.objects.create(username='creative_similarity', firebase_uid='creative_similarity',
                                       email='creative_similarity@example.com', role='creative_moderator')
        reference = Artwork.objects.create(artist=self.other, title='Reference', price=50, status='approved')
        self.art.status = 'declined'
        self.art.automated_block_reason = 'high_similarity'
        self.art.decline_reason = 'Suspected duplicate: 93% similarity. You may appeal.'
        self.art.save()
        ArtworkSimilarityMatch.objects.create(artwork=self.art, reference_artwork=reference, phash_distance=1,
            dhash_distance=1, confidence_score=.93, review_status='auto_blocked')
        self.assertEqual(self.report(self.other, concern='rejected_artwork', reference_id=self.art.pk).status_code, 400)
        appeal = self.report(self.artist, concern='rejected_artwork', reference_id=self.art.pk).data['id']
        self.assertEqual(self.review_appealed_artwork(creative, status='approved').status_code, 400)
        note = 'Reviewed original process files and permission from the recorded creator.'
        result = self.review_appealed_artwork(creative, status='approved', review_note=note)
        self.assertEqual(result.status_code, 200)
        self.art.refresh_from_db()
        self.assertEqual(self.art.status, 'approved')
        self.assertEqual(self.art.automated_block_reason, '')
        self.assertEqual(SupportTicket.objects.get(pk=appeal).status, 'resolved')
        self.assertTrue(ArtworkReviewLog.objects.filter(artwork=self.art, actor=creative, action='approved', reason=note).exists())
