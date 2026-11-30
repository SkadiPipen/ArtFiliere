from .platform_defaults import royalty_fee_text
from messaging.license_wording import wording, resolved_wording
import hashlib
import base64
from pathlib import Path
from .signature_images import signature_image
from io import BytesIO
from xml.sax.saxutils import escape
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.response import Response
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, KeepTogether
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from authentication.views import AuthenticatedAPIView
from authentication.permissions import IsAuthenticatedUser
from artworks.models import Artwork
from .models import Agreement
from blockchain.proofs import record_agreement_proof
from .compensation import compensation_summary
from .license_scope import scope_text
from .copyright_transfer import transfer_text
from .checkout_status import checkout_status


def party_name(user):
    full_name = " ".join(part.strip() for part in (user.first_name, user.middle_name, user.last_name) if part and part.strip())
    return f"({user.username}) {full_name}".strip()


def document_text(item):
    if getattr(item, 'artist_presigned_document', ''):
        return item.artist_presigned_document + '\n\nAUCTION WINNER DETAILS (license terms above remain unchanged)\n\n' + f'Winning buyer: {party_name(item.buyer)}\nFinal winning bid: PHP {item.price:.2f}\nShipping fees and delivery details, if applicable, are completed at checkout under the delivery policy above.\nThe artist signature covers the original auction terms above. The buyer signs the same terms together with these completed purchase details.'
    # Use the supplied wording with accepted values, without invented dates or fees.
    title = item.artwork.title if item.artwork else "Unavailable artwork"
    grant_key = 'commercial_grant' if item.license_type == 'commercial' else 'personal_grant'
    from .license_wording import SECTIONS
    rights = wording(item, grant_key, SECTIONS[grant_key]['default']).replace('{{exclusivity}}', item.exclusivity.replace('_', '-'))
    if item.license_scope:
        rights = wording(item, 'scoped_grant', SECTIONS['scoped_grant']['default']) + '\n' + scope_text(item.license_scope)
    exclusivity_key = {'exclusive': 'exclusive_rights', 'sole': 'sole_rights'}.get(item.exclusivity, 'nonexclusive_rights')
    exclusivity = wording(item, exclusivity_key, SECTIONS[exclusivity_key]['default'])
    transfer = item.license_scope.get('copyright_transfer') if item.license_scope else None
    sections = [
        "ART LICENSING AND COPYRIGHT ASSIGNMENT AGREEMENT" if transfer else "ART LICENSING AGREEMENT",
        f'between: {party_name(item.artist)} ("Artist"), and {party_name(item.buyer)} ("Client").',
        wording(item, 'parties', 'The Artist and Client are each referred to herein as a "Party" and collectively as the "Parties."'),
        '1. Scope of this Agreement',
        f'This Agreement applies to the artwork titled "{title}" (the "IMAGES"). This Agreement governs the relationship between the parties and no communication or other exchange shall modify the terms of this Agreement unless agreed to in writing.',
        '2. Rights', rights, exclusivity,
        transfer_text(transfer) if transfer else wording(item, 'copyright', 'Copyright ownership remains with the Artist. This Agreement grants a license and does not assign copyright ownership to the Client.'),
        'Artist use after assignment is governed by the express reservations in the assignment section.' if transfer else wording(item, 'portfolio', 'The Artist retains the right to display the Images in their portfolio, website, and for self-promotional purposes. Public viewing of this display does not grant any viewer a license.'),
        'Moral rights and authority',
        wording(item, 'moral_rights', 'The Artist retains moral rights, including attribution and protection against distortions or modifications prejudicial to honor or reputation. No moral-rights waiver is implied. Nothing here removes statutory exceptions or limitations, including fair use.'),
        wording(item, 'authority', 'The Artist confirms that they own or control the licensed rights and have obtained prior written consent from all copyright co-owners and any required employer, commissioner, or other right holder. The Client may request supporting documentation.'),
        wording(item, 'statutory_resale', 'Negotiated license royalties do not replace or waive any applicable statutory resale right in qualifying original works. Statutory resale obligations must be assessed separately; this agreement does not automatically calculate or settle them.'),
        wording(item, 'records', 'Platform certificates and blockchain records record transactions and document integrity; they do not establish authorship, create copyright, or constitute IPOPHL registration.'),
        '3. Term and agreed details', item.terms_snapshot,
        '4. Fees', f'The Client shall pay a total license fee of PHP {item.price}.',
        wording(item, 'payment_timing', "The total fee is due and payable through the Platform's payment system no later than ten (10) business days from the delivery of the Images."),
    ]
    if getattr(item, 'compensation_terms', None):
        # The commercial schedule must not be overridden by the legacy ten-day clause.
        sections[-3:] = [
            '4. Fees and commercial compensation',
            f'Artwork purchase payable through platform checkout: PHP {item.price} (including PHP {item.delivery_fee} delivery).',
            compensation_summary(item.compensation_type, item.compensation_terms),
            wording(item, 'commercial_payments', 'The agreed schedules and royalty calculations above govern commercial obligations. The artwork checkout does not collect future royalties. Approved royalties may be collected through the reporting service only with structured agreed terms and separate payer authorization. Scheduled flat-fee payments remain contractual obligations.'),
        ]
        if item.compensation_type == 'hybrid' and item.compensation_terms.get('subtype', '').startswith('upfront_'):
            sections.append(f'The upfront fee is PHP {item.price - item.delivery_fee}; delivery is separate. Royalties are payable in addition to this fee.')
    if item.delivery_type == "digital":
        sections += ['5. Digital Delivery', wording(item, 'digital_delivery', "The Artist shall deliver the Images to the Client in digital format via the Platform's delivery system or such other electronic means as the parties may agree. It is the Client's responsibility to verify that the Images are suitable for reproduction and to notify the Artist within five (5) business days if the Images are not deemed suitable.")]
    sections += ['6. Termination for Breach', wording(item, 'termination', 'If either party materially breaches this Agreement and fails to cure within fifteen (15) days after written notice, the non-breaching party may terminate this Agreement immediately. Upon termination for breach by Client, all rights granted shall immediately cease, and Client shall destroy all copies of the Images and certify such destruction in writing.')]
    if transfer:
        sections[-1] = wording(item, 'assignment_termination', 'For a material breach, the non-breaching party may seek remedies available under the agreement and applicable law after written notice and a fifteen-day opportunity to cure. Termination of a license does not automatically reverse a completed copyright assignment; any reassignment or other relief requires an express written agreement or applicable legal process.')
    if item.compensation_type in ('royalty', 'hybrid') and royalty_fee_text(item.platform_defaults_snapshot):
        sections.append(royalty_fee_text(item.platform_defaults_snapshot))
    return "\n\n".join(sections)


def signature_affixed(item, role):
    return bool(getattr(item, f'{role}_signed_at') and getattr(item, f'{role}_signature_image'))


def license_download_available(item):
    return bool(item.status == Agreement.Status.ACCEPTED and item.artist_accepted_at and item.buyer_accepted_at
                and signature_affixed(item, 'artist') and signature_affixed(item, 'buyer'))


def signing_data(item, user):
    text = item.document_snapshot or document_text(item)
    middle = (user.middle_name or '').strip()
    signing_name = ' '.join(part for part in (
        (user.first_name or '').strip(),
        middle[0].upper() + '.' if middle else '',
        (user.last_name or '').strip(),
    ) if part)
    return {"id": item.id, "document": text, "document_hash": hashlib.sha256(text.encode()).hexdigest(),
            "artist_presigned_document": item.artist_presigned_document,
            "artist_presigned_hash": hashlib.sha256(item.artist_presigned_document.encode()).hexdigest() if item.artist_presigned_document else '',
            "verification_code": item.verification_code,
            "signing_name": signing_name,
            "artist_signature_affixed": signature_affixed(item, 'artist'),
            "buyer_signature_affixed": signature_affixed(item, 'buyer'),
            "license_download_available": license_download_available(item),
            "artist_signed_at": item.artist_signed_at, "buyer_signed_at": item.buyer_signed_at,
            "authority_required": bool(item.license_scope),
            "checkout_status": checkout_status(item),
            "checkout_available": bool(item.artwork_id and not getattr(item, 'commission_contract', None)),
            "my_role": "artist" if user.id == item.artist_id else "buyer",
            "can_sign": bool(user.id == item.artist_id or (item.artist_signed_at and item.artist_signature_image)),
            "fully_signed": bool(item.artist_signed_at and item.buyer_signed_at and item.artist_signature_image and item.buyer_signature_image)}


class NumberedCanvas(Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pages = []
    def showPage(self):
        self.pages.append(dict(self.__dict__))
        self._startPage()
    def save(self):
        count = len(self.pages)
        for state in self.pages:
            self.__dict__.update(state)
            self.draw_header(self, None)
            self.setFillColor(HexColor('#000000'))
            self.setFont('Times-Roman', 9)
            self.drawString(20, A4[1] - 94, f'Page {self._pageNumber} of {count}')
            super().showPage()
        super().save()



def branded_document_header(canvas, doc, title='ART LICENSE AGREEMENT'):
    width, height = A4
    canvas.saveState()
    logo = Path(__file__).resolve().parents[2] / 'assets' / 'images' / 'logo.png'
    if logo.exists(): canvas.drawImage(str(logo), width/2-82, height-83, width=60, height=60, preserveAspectRatio=True, mask='auto')
    canvas.setFillColor(HexColor('#CB5053'))
    canvas.setFont('Times-Bold', 26)
    canvas.drawString(width/2-14, height-62, 'ArtFilier')
    canvas.setFillColor(HexColor('#000000')); canvas.setFont('Times-Roman', 9)
    for i, line in enumerate(['ArtFilier', 'Cebu, Philippines', '+63 931 445 5671', 'artfilier@gmail.com']):
        canvas.drawRightString(width-24, height-32-i*10, line)
    canvas.setFillColor(HexColor('#CB5053')); canvas.rect(0, height-138, width, 36, fill=1, stroke=0)
    canvas.setFillColor(HexColor('#FFFFFF')); canvas.setFont('Times-Bold', 21)
    canvas.drawCentredString(width/2, height-126, title)
    canvas.restoreState()

def render_pdf(item):
    output = BytesIO()
    styles = getSampleStyleSheet()
    for name in ('BodyText', 'Heading2'):
        styles[name].fontName = 'Times-Roman' if name == 'BodyText' else 'Times-Bold'
    styles['BodyText'].fontSize = 11
    styles['BodyText'].leading = 16
    styles['BodyText'].spaceAfter = 9
    styles['BodyText'].alignment = TA_JUSTIFY
    styles['Heading2'].spaceBefore = 12
    styles['Heading2'].spaceAfter = 9
    signature_style = ParagraphStyle('SignatureDetails', parent=styles['BodyText'], alignment=TA_LEFT)
    flow = []
    # Render each explicit line as its own paragraph, including older snapshots
    # whose scope and assignment clauses were stored in a single block.
    for block in (item.document_snapshot or document_text(item)).splitlines():
        block = block.strip()
        if not block:
            continue
        heading = (block.startswith('ART LICENSING') or block.startswith('COPYRIGHT ASSIGNMENT -')
                   or block == 'Moral rights and authority'
                   or (len(block) < 100 and block[:1].isdigit() and '. ' in block))
        flow.append(Paragraph(escape(block), styles['Heading2'] if heading else styles['BodyText']))
    signatures = [Paragraph('SIGNATURES', styles['Heading2'])]
    for role, label in [('artist', 'ARTIST'), ('buyer', 'BUYER / CLIENT')]:
        name = getattr(item, role + '_signature')
        date = getattr(item, role + '_signed_at')
        encoded = getattr(item, role + '_signature_image')
        signatures.append(Paragraph(label, styles['Heading2']))
        if encoded:
            image = Image(BytesIO(base64.b64decode(encoded.split(',', 1)[1])))
            image._restrictSize(200, 55)
            image.hAlign = 'LEFT'
            signatures.append(image)
        signatures.append(Paragraph(escape(f"Name: {name or 'Pending signature'}"), signature_style))
        signatures.append(Paragraph(escape(f"Date (UTC): {date.strftime('%Y-%m-%d %H:%M') if date else 'Pending'}"), signature_style))
    signatures.append(Paragraph(f'Document ID: {item.id}', signature_style))
    flow.append(KeepTogether(signatures))
    doc = SimpleDocTemplate(output, pagesize=A4, title='Art License Agreement', author='ArtFilier', leftMargin=36, rightMargin=36, topMargin=160, bottomMargin=35)
    def canvas_factory(*args, **kwargs):
        canvas = NumberedCanvas(*args, **kwargs)
        canvas.draw_header = branded_document_header
        return canvas
    doc.build(flow, canvasmaker=canvas_factory)
    return output.getvalue()

class AgreementSigningView(AuthenticatedAPIView):
    permission_classes = [IsAuthenticatedUser]

    def get(self, request, agreement_id, pdf=False):
        user = self.get_request_user(request)
        item = Agreement.objects.filter(pk=agreement_id).filter(Q(buyer=user) | Q(artist=user)).first()
        if not item:
            return Response({"error": "Agreement not found."}, status=404)
        if item.status != Agreement.Status.ACCEPTED:
            return Response({"error": "Both parties must agree before signing."}, status=409)
        if pdf:
            if not license_download_available(item):
                return Response({"error": "Both parties must confirm and sign before downloading the agreement."}, status=409)
            response = HttpResponse(render_pdf(item), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="agreement-{item.id}.pdf"'
            response['Cache-Control'] = 'private, no-store'
            return response
        return Response(signing_data(item, user))

    @transaction.atomic
    def post(self, request, agreement_id):
        user = self.get_request_user(request)
        agreements = Agreement.objects.filter(pk=agreement_id).filter(Q(buyer=user) | Q(artist=user))
        artwork = Artwork.objects.select_for_update().filter(pk__in=agreements.values('artwork_id')).first()
        item = agreements.select_for_update().first()
        if not item:
            return Response({"error": "Agreement not found."}, status=404)
        if item.status != Agreement.Status.ACCEPTED or not item.buyer_accepted_at or not item.artist_accepted_at:
            return Response({"error": "Both parties must agree before signing."}, status=409)
        name = request.data.get('signature', '')
        if not isinstance(name, str) or not 2 <= len(name.strip()) <= 200 or request.data.get('consent') is not True:
            return Response({"error": "Enter your full name and confirm your consent to sign."}, status=400)
        data = signing_data(item, user)
        if item.license_scope and user.id == item.artist_id and request.data.get('authority_confirmed') is not True:
            return Response({'error': 'Confirm your authority to license and any required written co-owner permissions.'}, status=400)
        if request.data.get('document_hash') != data['document_hash']:
            return Response({"error": "The document changed. Reload and review it before signing."}, status=409)
        role = data['my_role']
        if getattr(item, role + '_signed_at') and getattr(item, role + '_signature_image'):
            return Response(data)
        if artwork and artwork.status == Artwork.Status.REMOVED:
            return Response({'error': 'This post was taken down and is no longer available for new signatures.'}, status=409)
        if role == 'buyer' and not (item.artist_signed_at and item.artist_signature_image):
            return Response({'error': 'The artist must sign this agreement before the buyer can sign.'}, status=409)
        try:
            image = signature_image(request.data)
        except ValueError as error:
            return Response({'error': str(error)}, status=400)
        setattr(item, role + '_signature_image', image)
        item.document_snapshot = data['document']
        setattr(item, role + '_signature', name.strip())
        setattr(item, role + '_signed_at', timezone.now())
        item.save()
        from commissions.lifecycle import signatures_completed
        signatures_completed(item)
        if not getattr(item, 'commission_contract', None):
            from .notifications import notify_negotiation
            notify_negotiation(item, user, 'signed')
        # Only the final document, after both signatures, is eligible for a proof.
        if item.artist_signed_at and item.buyer_signed_at and item.artist_signature_image and item.buyer_signature_image:
            record_agreement_proof(item)
        return Response(signing_data(item, user))
