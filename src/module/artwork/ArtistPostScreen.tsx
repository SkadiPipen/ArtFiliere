import AuctionScheduleField from './components/AuctionScheduleField';
import ArtworkSizeFields, { ArtworkDimensionFields, type PhysicalDimensionUnit } from './components/ArtworkSizeFields';
import { COLORS } from '@/constants/colors';
import { goBackOr } from '@/services/navigation';
import ProductImage from '@/components/ProductImage';
import TransactionHeader from '@/components/TransactionHeader';
import { Text, TextInput } from '@/components/Typography';
import CategoryPicker from './components/CategoryPicker';
import { categoryLabel, MAX_ARTWORK_CATEGORIES } from '@/services/artworkCategories';
import Toast from "@/components/Toast";
import { auth } from "@/firebase/config";
import API_URL from "@/services/api";
import { screeningScoreLabel, type ScreeningScore } from '@/services/artworkScreening';
import AgreementPaper from '@/module/messages/components/AgreementPaper';
import SignaturePad, { Strokes } from '@/module/chat-negotiations/SignaturePad';
import { purchaseRequest } from '@/services/purchases';
import AgreementDocument, {
  type AgreementTerms,
} from "@/module/messages/components/AgreementDocument";
import * as ImagePicker from "expo-image-picker";
import { useLocalSearchParams, useRouter } from "expo-router";
import { ImagePlus, Plus, Sparkles, X } from "lucide-react-native";
import { useEffect, useRef, useState } from "react";
import { ActivityIndicator, Image, Modal, Platform, Pressable, ScrollView, StyleSheet, TouchableOpacity, useWindowDimensions, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

const ART_TYPES = ["Physical", "Digital"];
type ImageScreening = ScreeningScore & { status: 'clear' | 'review_required'; threshold: number; image_index: number };

type ToastState = {
  visible: boolean;
  message: string;
  type: "success" | "error";
};

export default function ArtistPostScreen() {
  const router = useRouter();
  const { mode } = useLocalSearchParams<{ mode?: string }>();
  const { width } = useWindowDimensions();
  const [pageWidth, setPageWidth] = useState(width);
  const [imageData, setImageData] = useState("");
  const [screening, setScreening] = useState<ImageScreening | null>(null);
  const [screeningBusy, setScreeningBusy] = useState(false);
  const [screeningError, setScreeningError] = useState('');
  const [screeningRetry, setScreeningRetry] = useState(0);
  const [screeningConfig, setScreeningConfig] = useState<{ provider_name: string; external_service: boolean } | null>(null);
  const [screeningConfigError, setScreeningConfigError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setScreeningConfigError('');
    (async () => {
      try {
        const user = auth.currentUser;
        if (!user) throw new Error('Please log in again.');
        const response = await fetch(`${API_URL}/api/users/artworks/screen-image/`, {
          signal: controller.signal, headers: { Authorization: `Bearer ${await user.getIdToken()}` },
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Unable to load screening settings.');
        if (!controller.signal.aborted) setScreeningConfig(data);
      } catch (error: any) {
        if (!controller.signal.aborted) setScreeningConfigError(error.message || 'Unable to load screening settings.');
      }
    })();
    return () => controller.abort();
  }, [screeningRetry]);
  const [submissionResult, setSubmissionResult] = useState<{ blocked: boolean; message: string; artworkId?: number; reason?: string } | null>(null);
  const [additionalImages, setAdditionalImages] = useState<string[]>([
    "",
    "",
    "",
  ]);
  useEffect(() => {
    setScreening(null); setScreeningError('');
    if (!imageData || !screeningConfig) { setScreeningBusy(!!imageData); return; }
    let active = true;
    const controller = new AbortController();
    setScreeningBusy(true);
    const timer = setTimeout(async () => {
      try {
        const user = auth.currentUser;
        if (!user) throw new Error('Please log in again.');
        const token = await user.getIdToken();
        const started = Date.now();
        while (active && !controller.signal.aborted) {
          const response = await fetch(`${API_URL}/api/users/artworks/screen-image/`, {
            method: 'POST', signal: controller.signal,
            headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: JSON.stringify({ image_data: imageData, additional_images: additionalImages.filter(Boolean) }),
          });
          const data = await response.json();
          if (response.status === 202) {
            if (Date.now() - started > 120000) throw new Error('Screening is taking longer than usual. Retry shortly; your existing scan will be reused.');
            await new Promise(resolve => setTimeout(resolve, 2000));
            continue;
          }
          if (!response.ok) throw new Error(data.error || 'Image screening failed.');
          if (active) setScreening(data);
          break;
        }
      } catch (error: any) { if (active) setScreeningError(error.message || 'Unable to check the image.'); }
      finally { if (active) setScreeningBusy(false); }
    }, 400);
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [imageData, additionalImages, screeningRetry, screeningConfig]);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [categories, setCategories] = useState<string[]>([]);
  const [hours, setHours] = useState("");
  const [hourlyRate, setHourlyRate] = useState("");
  const [materials, setMaterials] = useState("0");
  const [artType, setArtType] = useState("Physical");
  const [physicalFormat, setPhysicalFormat] = useState('original');
  const [stockQuantity, setStockQuantity] = useState('1');
  const [editionSize, setEditionSize] = useState('');
  const [medium, setMedium] = useState('');
  const [height, setHeight] = useState('');
  const [artworkWidth, setArtworkWidth] = useState('');
  const [physicalUnit, setPhysicalUnit] = useState<PhysicalDimensionUnit>('cm');
  const dimensionUnit = artType === 'Digital' ? 'px' : physicalUnit;
  const [suggestedTags, setSuggestedTags] = useState<string[]>([]);
  const [selectedAiTags, setSelectedAiTags] = useState<string[]>([]);
  const [customTags, setCustomTags] = useState<string[]>([]);
  const [customTagInput, setCustomTagInput] = useState("");
  const [generatingTags, setGeneratingTags] = useState(false);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<ToastState>({
    visible: false,
    message: "",
    type: "success",
  });
  const [saleType, setSaleType] = useState<"Auction" | "Direct Sell" | "Portfolio Only">(
    mode === 'portfolio' ? 'Portfolio Only' : 'Auction',
  );
  const portfolioOnly = saleType === 'Portfolio Only';

  useEffect(() => {
    let active = true;
    const loadDefaultHourlyRate = async () => {
      const user = auth.currentUser;
      if (!user) return;
      try {
        const response = await fetch(`${API_URL}/auth/me/`, {
          headers: { Authorization: `Bearer ${await user.getIdToken()}` },
        });
        const data = await response.json();
        if (active && response.ok && data.default_hourly_rate) {
          setHourlyRate(
            (current) => current || String(data.default_hourly_rate),
          );
        }
      } catch {
        // The artist can still enter a rate manually if the saved default is unavailable.
      }
    };
    loadDefaultHourlyRate();
    return () => {
      active = false;
    };
  }, []);

  // Auction config states
  const [bidIncrement, setBidIncrement] = useState("100.00");
  const [startingTime, setStartingTime] = useState("");
  const [endTime, setEndTime] = useState("");
  const [auctionDateError, setAuctionDateError] = useState("");
  const [customStartingBid, setCustomStartingBid] = useState("");
  const [auctionLicenseType, setAuctionLicenseType] = useState("personal");
  const [auctionExclusivity, setAuctionExclusivity] = useState("non_exclusive");
  const [auctionDeliveryType, setAuctionDeliveryType] = useState("physical");
  const [auctionTerms, setAuctionTerms] = useState("");
  const [auctionTemplateId, setAuctionTemplateId] = useState<number | null>(null);
  const [auctionTermsOpen, setAuctionTermsOpen] = useState(false);
  const [auctionTermsConfirmed, setAuctionTermsConfirmed] = useState(false);
  const [loadingAuctionTerms, setLoadingAuctionTerms] = useState(false);
  const [auctionDocument, setAuctionDocument] = useState<{ document: string; document_hash: string } | null>(null);
  const [auctionSignatureName, setAuctionSignatureName] = useState('');
  const [auctionStrokes, setAuctionStrokes] = useState<Strokes>([]);
  const [auctionSignatureImage, setAuctionSignatureImage] = useState('');
  const [auctionDrawing, setAuctionDrawing] = useState(false);
  const [signatureRevision, setSignatureRevision] = useState(0);
  const [preparingDocument, setPreparingDocument] = useState(false);
  const [auctionAgreementError, setAuctionAgreementError] = useState('');
  const agreementScrollRef = useRef<ScrollView>(null);
  const preparedDocumentY = useRef(0);
  const auctionSignatureY = useRef(0);
  useEffect(() => {
    setAuctionAgreementError('');
    setAuctionDocument(null); setAuctionTermsConfirmed(false); setAuctionStrokes([]); setAuctionSignatureImage(''); setSignatureRevision(value => value + 1);
  }, [title, auctionTerms, auctionTemplateId, auctionLicenseType, auctionExclusivity, auctionDeliveryType]);
  const prepareAuctionDocument = async () => {
    if (preparingDocument) return;
    setAuctionAgreementError('');
    if (!title.trim()) {
      setAuctionAgreementError('Enter the artwork title on the posting form before reviewing and signing the agreement.');
      return;
    }
    if (loadingAuctionTerms || !auctionTemplateId || !auctionTerms.trim()) {
      setAuctionAgreementError(loadingAuctionTerms ? 'The platform agreement is still loading. Please try again shortly.' : 'The platform agreement could not be loaded. Reload the posting page and try again.');
      return;
    }
    setPreparingDocument(true);
    try {
      const result = await purchaseRequest('users/artworks/auction-agreement-preview/', 'POST', {
        title, art_type: artType.toLowerCase(), auction_agreement_template_id: auctionTemplateId, auction_terms: auctionTerms,
        auction_license_type: auctionLicenseType, auction_exclusivity: auctionExclusivity, auction_delivery_type: auctionDeliveryType,
      });
      if (!result || typeof result.document !== 'string' || !result.document.trim() || typeof result.document_hash !== 'string' || !result.document_hash) {
        throw new Error('The server did not return the full agreement. Please try again.');
      }
      setAuctionDocument(result); setAuctionTermsConfirmed(false); setAuctionStrokes([]); setAuctionSignatureImage(''); setSignatureRevision(value => value + 1);
    } catch (e: any) { setAuctionAgreementError(e.message || 'Unable to prepare the agreement. Please try again.'); }
    finally { setPreparingDocument(false); }
  };
  const uploadAuctionSignature = async () => {
    try {
      const result = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images'], base64: true, quality: 1 });
      if (result.canceled) return;
      const asset = result.assets[0];
      if (!asset.base64?.startsWith('iVBOR') || (asset.mimeType && asset.mimeType !== 'image/png')) throw new Error('Choose a transparent PNG signature.');
      setAuctionSignatureImage(`data:image/png;base64,${asset.base64}`);
      setAuctionTermsConfirmed(false);
      setAuctionStrokes([]); setSignatureRevision(value => value + 1);
    } catch (e: any) { showToast(e.message, 'error'); }
  };

  useEffect(() => {
    let active = true;
    const loadAuctionAgreement = async () => {
      try {
        setLoadingAuctionTerms(true);
        await auth.authStateReady();
        if (!active) return;
        const user = auth.currentUser;
        if (!user) throw new Error('Sign in with your artist account to load the auction agreement.');
        const response = await fetch(
          `${API_URL}/api/users/artworks/auction-agreement-defaults/`,
          { headers: { Authorization: `Bearer ${await user.getIdToken()}` } },
        );
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Unable to load the platform agreement.");
        if (active) {
          setAuctionTemplateId(data.id);
          setAuctionTerms((current) => current || data.body || "");
        }
      } catch (error: any) {
        if (active) showToast(error.message || "Unable to load the platform agreement.", "error");
      } finally {
        if (active) setLoadingAuctionTerms(false);
      }
    };
    loadAuctionAgreement();
    return () => {
      active = false;
    };
  }, []);

  const auctionAgreement: AgreementTerms = {
    terms: auctionTerms,
    licenseType: auctionLicenseType,
    exclusivity: auctionExclusivity,
    deliveryType: auctionDeliveryType,
    compensationType: "one_time",
  };

  const updateAuctionAgreement = (next: AgreementTerms) => {
    setAuctionAgreementError('');
    setAuctionTerms(next.terms);
    setAuctionLicenseType(next.licenseType);
    setAuctionExclusivity(next.exclusivity);
    setAuctionDeliveryType(next.deliveryType);
    setArtType(next.deliveryType === 'physical' ? 'Physical' : 'Digital');
    setAuctionTermsConfirmed(false);
  };

  const calculatedPrice = (
    (Number(hours) * Number(hourlyRate) +
      (artType.toLowerCase() === "physical" ? Number(materials) : 0)) *
    1.1
  ).toFixed(2);
  const price =
    saleType === "Auction"
      ? customStartingBid
      : calculatedPrice;
  const todayLocal = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Manila', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date());
  const auctionInstant = (value: string) => new Date(`${value}:00+08:00`);

  const validateAuctionDates = (start = startingTime, end = endTime) => {
    if (!start || !end) return "Choose both an auction start and end date.";
    const startDate = auctionInstant(start);
    const endDate = auctionInstant(end);
    if (Number.isNaN(startDate.getTime()) || Number.isNaN(endDate.getTime())) {
      return "Enter valid auction dates.";
    }
    if (start.slice(0, 10) < todayLocal) return "The auction start date cannot be before today.";
    if (endDate <= startDate) return "The auction end date must be later than the start date.";
    if (endDate <= new Date()) return "The auction must end in the future.";
    return "";
  };

  const showToast = (
    message: string,
    type: "success" | "error" = "success",
  ) => {
    if (auctionTermsOpen && type === 'error') setAuctionAgreementError(message);
    setToast({ visible: true, message, type });
  };

  const hideToast = () => setToast((prev) => ({ ...prev, visible: false }));

  const pickImage = async (gallerySlot?: number) => {
    const result = await ImagePicker.launchImageLibraryAsync({
      allowsEditing: true,
      quality: 0.7,
      base64: true,
    });
    if (!result.canceled && result.assets[0].base64) {
      const selectedImage = `data:${result.assets[0].mimeType || "image/jpeg"};base64,${result.assets[0].base64}`;
      if (gallerySlot === undefined) {
        setImageData(selectedImage);
      } else {
        setAdditionalImages((current) =>
          current.map((image, index) =>
            index === gallerySlot ? selectedImage : image,
          ),
        );
      }
    }
  };

  const generateTags = async () => {
    if (description.trim().length < 20 || generatingTags) return;
    try {
      setGeneratingTags(true);
      const user = auth.currentUser;
      if (!user) return;
      const response = await fetch(
        `${API_URL}/api/users/artworks/suggest-tags/`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${await user.getIdToken()}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ description }),
        },
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      const nextSuggestions = Array.isArray(data.tags) ? data.tags : [];
      setSuggestedTags(nextSuggestions);
      setSelectedAiTags(
        nextSuggestions.slice(0, Math.max(0, 5 - customTags.length)),
      );
    } catch (error: any) {
      showToast(error.message || "Unable to generate tags right now.", "error");
    } finally {
      setGeneratingTags(false);
    }
  };

  const selectedTagCount = selectedAiTags.length + customTags.length;

  const toggleSuggestedTag = (tag: string) => {
    if (selectedAiTags.includes(tag)) {
      setSelectedAiTags((current) => current.filter((item) => item !== tag));
      return;
    }
    if (selectedTagCount >= 5) {
      showToast("Choose up to 5 tags in total.", "error");
      return;
    }
    setSelectedAiTags((current) => [...current, tag]);
  };

  const addCustomTag = () => {
    const normalized = customTagInput
      .trim()
      .toLowerCase()
      .replace(/[\s-]+/g, "_");
    if (
      !/^[a-z0-9]+(?:_[a-z0-9]+)*$/.test(normalized) ||
      normalized.length < 2 ||
      normalized.length > 40
    ) {
      return showToast(
        "Use 2–40 letters or numbers for a manual tag.",
        "error",
      );
    }
    if (customTags.length >= 3) {
      return showToast("You can add up to 3 manual tags.", "error");
    }
    if (selectedTagCount >= 5) {
      return showToast("Choose up to 5 tags in total.", "error");
    }
    if (
      customTags.includes(normalized) ||
      selectedAiTags.includes(normalized)
    ) {
      return showToast("That tag is already selected.", "error");
    }
    setCustomTags((current) => [...current, normalized]);
    setCustomTagInput("");
  };

  const submit = async () => {
    if (saving || submissionResult) return;
    const physicalStock = physicalFormat === 'original' || saleType === 'Auction' ? 1 : Number(stockQuantity);
    if (artType === 'Physical') {
      if (!Number.isInteger(physicalStock) || physicalStock < 1 || physicalStock > 99999) {
        return showToast('Available quantity must be a whole number from 1 to 99,999.', 'error');
      }
      if (physicalFormat === 'limited_edition' && (!Number.isInteger(Number(editionSize)) || Number(editionSize) < physicalStock || Number(editionSize) > 99999)) {
        return showToast('Total edition size must be a whole number at least as large as available quantity, up to 99,999.', 'error');
      }
      if (physicalFormat !== 'original' && saleType === 'Auction' && auctionExclusivity !== 'non_exclusive') {
        return showToast('Print auctions must use non-exclusive terms.', 'error');
      }
    }
    if (screeningBusy || !screening) return showToast(screeningError || 'Wait for image screening to finish before submitting.', 'error');
    if (!categories.length || categories.length > MAX_ARTWORK_CATEGORIES) {
      return showToast(`Choose 1–${MAX_ARTWORK_CATEGORIES} artwork categories.`, 'error');
    }
    if (!imageData || !title.trim() || !description.trim()) {
      return showToast(
        "Add an image, artwork name, and description.",
        "error",
      );
    }

    const measurements = [height.trim(), artworkWidth.trim()].map(value => value.replace(',', '.'));
    const measurementPattern = dimensionUnit === 'px' ? /^\d+$/ : /^(?:\d+(?:\.\d+)?|\.\d+)$/;
    if (!measurements.every(value => measurementPattern.test(value) && Number(value) > 0)) {
      return showToast(dimensionUnit === 'px'
        ? 'Enter a positive whole number for both height and width in pixels.'
        : 'Enter a positive number for both height and width.', 'error');
    }
    if (artType === 'Physical' && !medium.trim()) {
      return showToast('Enter the medium used for the physical artwork.', 'error');
    }
    if (saleType === "Direct Sell") {
      if (Number(hours) <= 0 || Number(hourlyRate) <= 0) {
        return showToast(
          "Enter valid hours worked and an hourly rate to calculate the listing price.",
          "error",
        );
      }
    } else if (saleType === 'Auction' && Number(price) <= 0) {
      return showToast("Enter a valid starting bid.", "error");
    }

    if (saleType === "Auction" && (!auctionTemplateId || !auctionTermsConfirmed)) {
      return showToast(
        "Review and confirm the auction Terms & Agreements before submitting.",
        "error",
      );
    }
    if (saleType === 'Auction' && (!auctionDocument || auctionSignatureName.trim().length < 2 || (!auctionStrokes.length && !auctionSignatureImage))) {
      return showToast('Open the auction agreement, review the full document and sign before submitting.', 'error');
    }

    if (saleType === "Auction") {
      const dateError = validateAuctionDates();
      setAuctionDateError(dateError);
      if (dateError) return showToast(dateError, "error");
    }

    // Auction incrementation and time duration
    if (saleType === "Auction") {
      if (!bidIncrement || parseFloat(bidIncrement) <= 0) {
        return showToast("Please provide a valid bid increment.", "error");
      }
    }

    try {
      setSaving(true);
      const user = auth.currentUser;
      if (!user) throw new Error("Please log in again.");
      const token = await user.getIdToken();

      // Payload
      const payload: any = {
        image_data: imageData,
        additional_images: additionalImages.filter(Boolean),
        title,
        description,
        category: categoryLabel(categories[0]),
        categories,
        selected_ai_tags: selectedAiTags,
        custom_tags: customTags,
        price: portfolioOnly ? undefined : price,
        sale_type: saleType,
        hours,
        hourly_rate: hourlyRate,
        material_cost: materials,
        art_type: artType.toLowerCase(),
        physical_format: artType === 'Physical' ? physicalFormat : 'original',
        stock_quantity: artType === 'Physical' ? physicalStock : 1,
        edition_size: artType === 'Physical' && physicalFormat === 'limited_edition' ? Number(editionSize) : null,
        medium: artType === 'Digital' ? 'Digital' : medium.trim(),
        dimensions: `${measurements.join(' × ')} ${dimensionUnit}`,
        auction_license_type: auctionLicenseType,
        auction_exclusivity: auctionExclusivity,
        auction_delivery_type: auctionDeliveryType,
        auction_terms: auctionTerms.trim(),
        auction_agreement_template_id: auctionTemplateId,
        auction_terms_confirmed: auctionTermsConfirmed,
        auction_document_hash: auctionDocument?.document_hash,
        auction_signature_name: auctionSignatureName.trim(),
        auction_signature_consent: auctionTermsConfirmed,
        ...(auctionSignatureImage ? { signature_image: auctionSignatureImage } : { signature_strokes: auctionStrokes }),
      };

      // Appended custom auction if artist chose auc
      if (saleType === "Auction") {
        payload.starting_bid = price || customStartingBid;
        payload.starting_price = price || customStartingBid;
        payload.bid_increment = bidIncrement;
        if (startingTime)
          payload.starting_time = auctionInstant(startingTime).toISOString();
        if (endTime) payload.end_time = auctionInstant(endTime).toISOString();
      }

      const response = await fetch(`${API_URL}/api/users/artworks/`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });

      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      if (data.automated_block_reason || data.ai_screening?.status === 'review_required') {
        setSubmissionResult({ blocked: !!data.automated_block_reason, artworkId: data.id, reason: data.automated_block_reason, message: data.message || 'Your submission is held for review and is not published.' });
        return;
      }
      showToast(
        data.similarity_review_required
          ? "Submitted and held for similarity review before approval."
          : "Sent to the Creative Moderator for review.",
        "success",
      );
      setTimeout(() => router.replace(portfolioOnly ? '/my-portfolio' : '/(home)'), 500);
    } catch (error: any) {
      showToast(error.message || "Please try again.", "error");
    } finally {
      setSaving(false);
    }
  };

  const handleBack = () => {
    goBackOr('/(home)/profile');
  };

  return (
    <SafeAreaView style={styles.page} onLayout={event => setPageWidth(event.nativeEvent.layout.width)}>
      <Modal visible={!!submissionResult} transparent animationType="fade" onRequestClose={() => { setSubmissionResult(null); router.replace('/(home)'); }}>
        <View style={{ flex: 1, backgroundColor: '#0006', alignItems: 'center', justifyContent: 'center', padding: 24 }}><View style={{ width: '100%', maxWidth: 500, backgroundColor: '#FFFDF8', borderRadius: 16, padding: 24, gap: 18 }}>
          <Text style={{ fontSize: 22, fontWeight: '800', color: '#A74646' }}>{submissionResult?.blocked ? 'Artwork not published' : 'Held for AI review'}</Text>
          <Text>{submissionResult?.message}</Text><Text>The submission is saved privately in your artwork history.</Text>
            {submissionResult?.reason === 'high_similarity' && !!submissionResult.artworkId && <Pressable accessibilityRole="button" onPress={() => {
              const artworkId = String(submissionResult.artworkId);
              setSubmissionResult(null);
              router.replace({ pathname: '/support', params: { artworkId } });
            }} style={{ padding: 14, borderRadius: 10, borderWidth: 1, borderColor: '#B95353' }}><Text style={{ color: '#A74646', fontWeight: '700', textAlign: 'center' }}>Appeal auto-decline</Text></Pressable>}

          <Pressable accessibilityRole="button" onPress={() => { setSubmissionResult(null); router.replace('/(home)'); }} style={{ padding: 14, borderRadius: 10, backgroundColor: '#B95353' }}><Text style={{ color: '#FFF', fontWeight: '700', textAlign: 'center' }}>Done</Text></Pressable>
        </View></View>
      </Modal>
      <TransactionHeader title="Create a post" onBack={handleBack} />
      <ScrollView contentContainerStyle={styles.scroll}>
        <View style={[styles.card, pageWidth < 700 && styles.cardMobile]}>
          <View style={[styles.assetsPanel, pageWidth < 700 && styles.panelMobile]}>
            <Text style={styles.panelTitle}>ASSET PHOTOS</Text>
            <Text style={styles.label}>Upload Asset Images:</Text>
            <Text style={styles.helper}>Uploaded images are sent to TruthScan for AI screening. Its results can be wrong and do not prove authorship.</Text>
            {!!screeningConfigError && <View><Text style={{ color: '#A74646' }}>{screeningConfigError}</Text><Pressable onPress={() => setScreeningRetry(value => value + 1)}><Text>Retry screening setup</Text></Pressable></View>}
            <View style={styles.photoRow}>
              <View style={styles.photoSlot}>
              <TouchableOpacity accessibilityLabel="Choose cover artwork"
                style={styles.primaryPhoto}
                onPress={() => pickImage()}
              >
                {imageData ? (
                  <ProductImage
                    source={{ uri: imageData }}
                    style={styles.selectedImage}
                  />
                ) : (
                  <Plus size={38} color={COLORS.red} />
                )}
              </TouchableOpacity>
              {!!imageData && <Pressable accessibilityRole="button" accessibilityLabel="Remove cover artwork" onPress={() => setImageData('')} style={styles.removePhoto}><X size={15} color={COLORS.white} /></Pressable>}
              </View>
              {[0, 1, 2].map((slot) => (
                <View key={slot} style={styles.photoSlot}>
                <TouchableOpacity accessibilityLabel={`Choose gallery image ${slot + 1}`}
                  style={styles.emptyPhoto}
                  onPress={() => pickImage(slot)}
                >
                  {additionalImages[slot] ? (
                    <ProductImage
                      source={{ uri: additionalImages[slot] }}
                      style={styles.selectedImage}
                    />
                  ) : (
                    <ImagePlus size={18} color="#D8C9A9" />
                  )}
                </TouchableOpacity>
                {!!additionalImages[slot] && <Pressable accessibilityRole="button" accessibilityLabel={`Remove gallery image ${slot + 1}`} onPress={() => setAdditionalImages(images => images.map((image, index) => index === slot ? '' : image))} style={styles.removePhoto}><X size={15} color={COLORS.white} /></Pressable>}
                </View>
              ))}
            </View>
            <Text style={styles.helper}>
              Your first image is used as the artwork cover.
            </Text>
            {!!imageData && <View accessibilityLiveRegion="polite" style={{ marginTop: 12, padding: 14, borderRadius: 12, backgroundColor: screening?.status === 'review_required' ? '#FFF1E7' : '#F4F1EB', gap: 8 }}>
              <Text style={{ fontWeight: '800', color: '#6D4D45' }}>AI image screening{screening?.provider_name ? ` · ${screening.provider_name}` : ''}</Text>
              {screeningBusy ? <View style={{ flexDirection: 'row', gap: 8 }}><ActivityIndicator color="#B95353" /><Text>Checking uploaded images…</Text></View> : screeningError ? <><Text style={{ color: '#A74646' }}>{screeningError}</Text><Pressable accessibilityRole="button" onPress={() => setScreeningRetry(value => value + 1)} style={{ paddingVertical: 10 }}><Text style={{ color: '#A74646', fontWeight: '700' }}>Retry screening</Text></Pressable></> : screening && <>
                <Text style={{ fontWeight: '700', color: '#6D4D45' }}>{screeningScoreLabel(screening)}</Text>
                <Text>{screening.image_index === 0 ? 'Cover image' : `Additional image ${screening.image_index}`}. {screening.status === 'review_required' ? `An AI-generation or AI-editing score reaches the ${(screening.threshold * 100).toFixed(0)}% review threshold. You can submit for moderator review. Approved artwork will carry the AI generated label.` : 'No AI flag triggered. You can continue with normal artwork review.'}</Text>
                <Text style={styles.helper}>Confidence is not the percentage of the artwork made by AI. A Real classification or low score does not certify human authorship.</Text>
              </>}
            </View>}
            <View style={styles.rule} />
            <Text style={styles.soldTitle}>Post type</Text>
            <View style={styles.saleRow}>
              <TouchableOpacity accessibilityRole="button" accessibilityState={{ selected: portfolioOnly }}
                onPress={() => setSaleType('Portfolio Only')} style={portfolioOnly ? styles.saleSelected : styles.saleOption}>
                <Text style={portfolioOnly ? styles.saleSelectedText : styles.saleOptionText}>Portfolio only</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => setSaleType("Auction")}
                style={
                  saleType === "Auction"
                    ? styles.saleSelected
                    : styles.saleOption
                }
              >
                <Text
                  style={
                    saleType === "Auction"
                      ? styles.saleSelectedText
                      : styles.saleOptionText
                  }
                >
                  Auction
                </Text>
              </TouchableOpacity>

              <TouchableOpacity
                onPress={() => setSaleType("Direct Sell")}
                style={
                  saleType === "Direct Sell"
                    ? styles.saleSelected
                    : styles.saleOption
                }
              >
                <Text
                  style={
                    saleType === "Direct Sell"
                      ? styles.saleSelectedText
                      : styles.saleOptionText
                  }
                >
                  Sell artwork
                </Text>
              </TouchableOpacity>
            </View>
            {portfolioOnly && <Text style={styles.pricingHint}>After review, this work appears in your portfolio for display.</Text>}
          </View>

          <View
            style={[styles.detailsPanel, pageWidth < 700 && styles.panelMobile]}
          >
            <Text style={styles.panelTitle}>ASSET DETAILS</Text>
            <Text style={styles.label}>Art Piece Name:</Text>
            <TextInput
              style={styles.input}
              value={title}
              onChangeText={setTitle}
              placeholder="Name your artwork"
            />
            <Text style={styles.label}>Type of Art:</Text>
            <View style={styles.pillRow}>
              {ART_TYPES.map((type) => (
                <TouchableOpacity
                  key={type}
                  onPress={() => {
                    setArtType(type);
                    if (saleType === "Auction") {
                      setAuctionDeliveryType(type.toLowerCase());
                      setAuctionTermsConfirmed(false);
                    }
                  }}
                  style={[
                    styles.typePill,
                    artType === type && styles.typePillActive,
                  ]}
                >
                  <Text
                    style={[
                      styles.typeText,
                      artType === type && styles.typeTextActive,
                    ]}
                  >
                    {type}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
            <ArtworkSizeFields digital={artType === 'Digital'} medium={medium} onMediumChange={setMedium}
              dimensionFields={<ArtworkDimensionFields height={height} width={artworkWidth} unit={dimensionUnit}
                onHeightChange={setHeight} onWidthChange={setArtworkWidth} onUnitChange={setPhysicalUnit} />} />
            <View style={styles.tagHeader}>
              <Text style={styles.label}>AI tag suggestions:</Text>
              {generatingTags && (
                <ActivityIndicator size="small" color={COLORS.red} />
              )}
            </View>
            <Text style={styles.tagHint}>
              Choose the suggestions that truly fit your artwork. You can remove
              any suggestion.
            </Text>
            <View style={styles.tagRow}>
              {suggestedTags.length ? (
                suggestedTags.map((tag) => {
                  const selected = selectedAiTags.includes(tag);
                  return (
                    <TouchableOpacity
                      key={tag}
                      onPress={() => toggleSuggestedTag(tag)}
                      style={[styles.tag, selected && styles.tagActive]}
                    >
                      <Text
                        style={[
                          styles.tagText,
                          selected && styles.tagTextActive,
                        ]}
                      >
                        {selected ? "✓ " : ""}
                        {tag.replace(/_/g, " ")}
                      </Text>
                    </TouchableOpacity>
                  );
                })
              ) : (
                <Text style={styles.tagHint}>
                  Write a description to generate suggestions.
                </Text>
              )}
            </View>
            <TouchableOpacity
              style={styles.generateButton}
              onPress={generateTags}
              disabled={generatingTags || description.trim().length < 20}
            >
              <Sparkles size={14} color={COLORS.red} />
              <Text style={styles.generateText}>
                {generatingTags ? "Generating tags..." : "Generate tags"}
              </Text>
            </TouchableOpacity>
            <Text style={styles.label}>Manual tags:</Text>
            <Text style={styles.tagHint}>
              Add terms the AI missed, such as a specific subject or technique.
            </Text>
            <View style={styles.tagRow}>
              {customTags.map((tag) => (
                <TouchableOpacity
                  key={tag}
                  onPress={() =>
                    setCustomTags((current) =>
                      current.filter((item) => item !== tag),
                    )
                  }
                  style={[styles.tag, styles.customTag]}
                >
                  <Text style={styles.tagText}>{tag.replace(/_/g, " ")} ×</Text>
                </TouchableOpacity>
              ))}
            </View>
            <View style={styles.customTagInputRow}>
              <TextInput
                style={[styles.input, styles.customTagInput]}
                value={customTagInput}
                onChangeText={setCustomTagInput}
                onSubmitEditing={addCustomTag}
                placeholder="e.g. watercolor"
                maxLength={40}
              />
              <TouchableOpacity
                style={styles.addTagButton}
                onPress={addCustomTag}
              >
                <Text style={styles.addTagText}>Add</Text>
              </TouchableOpacity>
            </View>
            <Text style={styles.tagCounter}>
              {selectedTagCount}/5 selected · up to 3 manual tags
            </Text>
            <Text style={styles.label}>Description:</Text>
            <TextInput
              style={[styles.input, styles.description]}
              value={description}
              onChangeText={setDescription}
              onEndEditing={generateTags}
              multiline
              placeholder="Tell buyers about this piece..."
            />
            {/* Conditional Auction (shown only if artist choose auction in sold via) */}
            {saleType === "Auction" && (
              <View style={styles.auctionBox}>
                <Text style={styles.auctionHeaderTitle}>
                  SET AUCTION DETAILS
                </Text>
                <Text style={styles.label}>Bid Increment (Php):</Text>
                <TextInput
                  style={styles.input}
                  value={bidIncrement}
                  onChangeText={setBidIncrement}
                  keyboardType="decimal-pad"
                  placeholder="e.g. 100.00"
                />
                <Text style={styles.label}>Auction start (Philippine time)</Text>
                <AuctionScheduleField label="Auction start" value={startingTime} minimum={`${todayLocal}T00:00`} onChange={next => {
                  if (next && next.slice(0, 10) < todayLocal) { setAuctionDateError('Choose today or a later date.'); return; }
                  setStartingTime(next);
                  setAuctionDateError(endTime ? validateAuctionDates(next, endTime) : '');
                }} />
                <Text style={styles.label}>Auction end (Philippine time)</Text>
                <AuctionScheduleField label="Auction end" value={endTime} minimum={startingTime || `${todayLocal}T00:00`} onChange={next => {
                  if (next && next.slice(0, 10) < todayLocal) { setAuctionDateError('Choose today or a later date.'); return; }
                  setEndTime(next);
                  setAuctionDateError(startingTime ? validateAuctionDates(startingTime, next) : '');
                }} />
                {!!auctionDateError && <Text style={styles.dateError}>{auctionDateError}</Text>}
              </View>
            )}

            <View style={styles.rule} />
            <CategoryPicker value={categories} onChange={setCategories} />
            {artType === 'Physical' && <>
              <View style={styles.rule} />
              <Text style={styles.pricingTitle}>PHYSICAL COPIES</Text>
              <Text style={styles.label}>What are you selling?</Text>
              <View style={styles.pillRow}>
                {[['original', 'Original artwork'], ['print', 'Print / reproduction'], ['limited_edition', 'Limited edition']].map(([value, caption]) => (
                  <TouchableOpacity key={value} accessibilityRole="button" accessibilityState={{ selected: physicalFormat === value }}
                    onPress={() => setPhysicalFormat(value)} style={[styles.typePill, physicalFormat === value && styles.typePillActive]}>
                    <Text style={[styles.typeText, physicalFormat === value && styles.typeTextActive]}>{caption}</Text>
                  </TouchableOpacity>
                ))}
              </View>
              <Text style={styles.label}>Available quantity</Text>
              {physicalFormat === 'original' || saleType === 'Auction'
                ? <Text>{physicalFormat === 'original' ? '1 — one-of-a-kind original' : '1 — each auction sells one physical item'}</Text>
                : <TextInput accessibilityLabel="Available physical quantity" style={styles.input} value={stockQuantity} onChangeText={setStockQuantity} keyboardType="number-pad" placeholder="e.g. 12" />}
              {physicalFormat === 'limited_edition' && <>
                <Text style={styles.label}>Total edition size</Text>
                <TextInput accessibilityLabel="Total edition size" style={styles.input} value={editionSize} onChangeText={setEditionSize} keyboardType="number-pad" placeholder="e.g. 50 prints in the entire edition" />
              </>}
              <Text>Price is per copy. Each purchase is for one physical copy.</Text>
              {physicalFormat !== 'original' && <Text>Print copies use non-exclusive terms. Buying a copy does not transfer copyright or permission to reproduce it.</Text>}
            </>}
            {!portfolioOnly && <>
              <View style={styles.rule} />
              <Text style={styles.pricingTitle}>PRICING</Text>
            </>}

            {saleType === "Auction" && (
              <>
                <Text style={styles.label}>Starting Bid (PHP):</Text>
                <TextInput
                  style={styles.input}
                  value={customStartingBid}
                  onChangeText={setCustomStartingBid}
                  keyboardType="decimal-pad"
                  placeholder="Enter starting bid (e.g. 100.00)"
                />
                <View style={styles.agreementSummary}>
                  <Text style={styles.agreementTitle}>TERMS & AGREEMENTS</Text>
                  <Text style={styles.agreementCopy}>
                    Start with the platform document, set the license details for this artwork, and confirm it before publishing. Bidders will see these fixed terms before bidding.
                  </Text>
                  <TouchableOpacity
                    style={styles.agreementButton}
                    onPress={() => setAuctionTermsOpen(true)}
                  >
                    <Text style={styles.agreementButtonText}>
                      {loadingAuctionTerms
                        ? "Loading agreement…"
                        : auctionTermsConfirmed
                          ? "Review confirmed agreement"
                          : "Review and customize agreement"}
                    </Text>
                  </TouchableOpacity>
                  {auctionTermsConfirmed ? (
                    <Text style={styles.agreementConfirmed}>✓ Agreement reviewed and confirmed</Text>
                  ) : (
                    <Text style={styles.agreementRequired}>Review and confirmation are required for an auction.</Text>
                  )}
                </View>
              </>
            )}
            {saleType === "Direct Sell" && (
              <>
                <Text style={styles.label}>Hours worked</Text>
                <TextInput
                  style={styles.input}
                  value={hours}
                  onChangeText={setHours}
                  keyboardType="decimal-pad"
                />
                <Text style={styles.label}>Hourly rate (PHP)</Text>
                <TextInput
                  style={styles.input}
                  value={hourlyRate}
                  onChangeText={setHourlyRate}
                  keyboardType="decimal-pad"
                />
                {artType.toLowerCase() === "physical" && (
                  <>
                    <Text style={styles.label}>Material cost (PHP)</Text>
                    <TextInput
                      style={styles.input}
                      value={materials}
                      onChangeText={setMaterials}
                      keyboardType="decimal-pad"
                    />
                  </>
                )}
                <Text>
                  Includes 10% platform fee, before license and exclusivity
                  adjustments.
                </Text>
              </>
            )}
            {saleType === "Auction" && (
              <Text style={styles.pricingHint}>
                The starting bid is set by you. Platform fees are calculated
                only after a successful auction payment.
              </Text>
            )}
            {!portfolioOnly && <Text style={styles.pricePreview}>
              {saleType === "Auction"
                ? "Starting bid"
                : "Calculated listing price"}:
              Php. {price || "0000.00"}
            </Text>}

            <TouchableOpacity
              style={styles.submit}
              disabled={saving || screeningBusy || !screening || !!submissionResult}
              onPress={submit}
            >
              {saving ? (
                <ActivityIndicator color="#fff" />
              ) : (
                <Text style={styles.submitText}>Submit for review</Text>
              )}
            </TouchableOpacity>
          </View>
        </View>
      </ScrollView>
      <Modal
        visible={auctionTermsOpen}
        transparent
        animationType="fade"
        onRequestClose={() => setAuctionTermsOpen(false)}
      >
        <Pressable style={styles.agreementOverlay} onPress={() => setAuctionTermsOpen(false)}>
          <Pressable style={styles.agreementModal} onPress={(event) => event.stopPropagation()}>
            {auctionDocument && !auctionDrawing && <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, padding: 12 }}>
              <TouchableOpacity style={[styles.confirmAgreement, { flex: 1 }]} onPress={() => agreementScrollRef.current?.scrollTo({ y: Math.max(0, preparedDocumentY.current - 12), animated: true })}><Text style={styles.confirmAgreementText}>Read full agreement</Text></TouchableOpacity>
              <TouchableOpacity style={[styles.confirmAgreement, { flex: 1 }]} onPress={() => agreementScrollRef.current?.scrollTo({ y: Math.max(0, preparedDocumentY.current + auctionSignatureY.current - 12), animated: true })}><Text style={styles.confirmAgreementText}>Jump to signature</Text></TouchableOpacity>
            </View>}
            <ScrollView ref={agreementScrollRef} scrollEnabled={!auctionDrawing} contentContainerStyle={styles.agreementScroll}>
              <Text style={styles.agreementModalHeading}>Auction Terms & Agreements</Text>
              <Text style={styles.agreementModalHint}>
                Choose the license options, then review and sign the complete document. Approved auction license terms remain fixed; the winner signs after the auction ends.
              </Text>
              <AgreementDocument
                editable
                terms={auctionAgreement}
                onChange={updateAuctionAgreement}
              />
              <TouchableOpacity style={styles.confirmAgreement} disabled={preparingDocument} onPress={prepareAuctionDocument}><Text style={styles.confirmAgreementText}>{preparingDocument ? 'Preparing document…' : 'Review full agreement and sign'}</Text></TouchableOpacity>
              {!!auctionAgreementError && <Text accessibilityRole="alert" style={{ color: '#B33535', backgroundColor: '#FFF0ED', borderRadius: 8, padding: 14, lineHeight: 21 }}>{auctionAgreementError}</Text>}
              {auctionDocument && <View key={`auction-document-${signatureRevision}`} onLayout={event => { preparedDocumentY.current = event.nativeEvent.layout.y; }}>
                <Text style={styles.agreementModalHint}>Full agreement ready. Read the document, then enter your name and add your signature below.</Text>
                <AgreementPaper document={auctionDocument.document} />
                <View onLayout={event => { auctionSignatureY.current = event.nativeEvent.layout.y; }} />
                <TextInput accessibilityLabel="Artist full name for auction signature" placeholder="Your full name" value={auctionSignatureName} onChangeText={value => { setAuctionSignatureName(value); setAuctionTermsConfirmed(false); }} style={{ borderWidth: 1, borderColor: '#DDD', borderRadius: 8, padding: 12 }} />
                <SignaturePad key={signatureRevision} onDrawing={setAuctionDrawing} onChange={strokes => { setAuctionStrokes(strokes); setAuctionSignatureImage(''); setAuctionTermsConfirmed(false); }} />
                <TouchableOpacity style={styles.confirmAgreement} onPress={uploadAuctionSignature}><Text style={styles.confirmAgreementText}>Or upload a transparent PNG signature</Text></TouchableOpacity>
                {!!auctionSignatureImage && <Image source={{ uri: auctionSignatureImage }} style={{ width: '100%', height: 90 }} resizeMode="contain" />}
              </View>}
              {!!auctionDocument && !!auctionAgreementError && <Text accessibilityRole="alert" style={{ color: '#B33535', padding: 12, lineHeight: 21 }}>{auctionAgreementError}</Text>}
              <TouchableOpacity
                style={[
                  styles.confirmAgreement,
                  auctionTermsConfirmed && styles.confirmAgreementActive,
                ]}
                onPress={() => {
                  if (!auctionDocument || auctionSignatureName.trim().length < 2 || (!auctionStrokes.length && !auctionSignatureImage)) {
                    showToast("Review the full document, enter your name and draw or upload your signature.", "error");
                    return;
                  }
                  setAuctionAgreementError('');
                  setAuctionTermsConfirmed((current) => !current);
                }}
              >
                <Text style={styles.confirmAgreementText}>
                  {auctionTermsConfirmed ? "✓ Signed terms confirmed" : "I reviewed this agreement and consent to sign it"}
                </Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={styles.closeAgreement}
                onPress={() => setAuctionTermsOpen(false)}
              >
                <Text style={styles.closeAgreementText}>Done</Text>
              </TouchableOpacity>
            </ScrollView>
          </Pressable>
        </Pressable>
      </Modal>
      <Toast
        visible={toast.visible}
        message={toast.message}
        type={toast.type}
        onHide={hideToast}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: COLORS.pageBackground },
  scroll: { padding: 18, alignItems: "center" },
  card: {
    width: "100%",
    maxWidth: 1080,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    overflow: "hidden",
    backgroundColor: "#FFFFFF",
    flexDirection: "row",
    shadowColor: "#5A4438",
    shadowOpacity: 0.12,
    shadowRadius: 12,
    elevation: 3,
  },
  cardMobile: { flexDirection: "column" },
  assetsPanel: {
    width: "43%",
    minWidth: 280,
    backgroundColor: COLORS.pageBackground,
    padding: 28,
  },
  detailsPanel: { flex: 1, padding: 28, minWidth: 310 },
  panelMobile: { width: "100%", minWidth: 0 },
  panelTitle: {
    color: COLORS.red,
    fontWeight: "900",
    fontSize: 18,
    marginBottom: 13,
  },
  label: {
    color: COLORS.redDark,
    fontSize: 12,
    fontWeight: "700",
    marginBottom: 6,
    marginTop: 8,
  },
  photoRow: { flexDirection: "row", gap: 9, alignItems: "center" },
  photoSlot: { position: 'relative' },
  removePhoto: { position: 'absolute', top: -5, right: -4, width: 24, height: 24, borderRadius: 12, alignItems: 'center', justifyContent: 'center', backgroundColor: COLORS.redDark },
  primaryPhoto: {
    width: 72,
    height: 72,
    backgroundColor: "#FFF",
    borderRadius: 5,
    borderWidth: 1,
    borderColor: "#DCCFB4",
    alignItems: "center",
    justifyContent: "center",
    overflow: "hidden",
  },
  emptyPhoto: {
    width: 50,
    height: 50,
    backgroundColor: "#FFF",
    borderRadius: 5,
    borderWidth: 1,
    borderColor: "#DCCFB4",
    alignItems: "center",
    justifyContent: "center",
  },
  selectedImage: { width: "100%", height: "100%" },
  helper: { color: "#8D7D70", fontSize: 11, marginTop: 9 },
  rule: {
    height: 1,
    backgroundColor: COLORS.red,
    marginTop: 24,
    marginBottom: 10,
  },
  soldTitle: { color: COLORS.red, fontWeight: "900", fontSize: 17 },
  saleRow: { flexDirection: "row", flexWrap: "wrap", gap: 12, marginTop: 14 },
  saleSelected: {
    backgroundColor: COLORS.red,
    borderRadius: 16,
    paddingHorizontal: 25,
    paddingVertical: 6,
  },
  saleOption: {
    borderColor: "#E0D5D1",
    borderWidth: 1,
    backgroundColor: "#FFF",
    borderRadius: 16,
    paddingHorizontal: 25,
    paddingVertical: 6,
  },
  saleSelectedText: { color: "#FFF", fontSize: 12, fontWeight: "700" },
  saleOptionText: { color: COLORS.red, fontSize: 12, fontWeight: "700" },
  input: {
    borderWidth: 1,
    borderColor: "#DDD4CF",
    borderRadius: 6,
    paddingHorizontal: 10,
    minHeight: 35,
    color: "#3D302D",
    backgroundColor: "#FFF",
  },
  pillRow: { flexDirection: "row", gap: 8 },
  typePill: {
    borderWidth: 1,
    borderColor: "#D8CFCA",
    borderRadius: 18,
    paddingVertical: 5,
    paddingHorizontal: 22,
  },
  typePillActive: { backgroundColor: "#FFF3F1", borderColor: COLORS.red },
  typeText: { color: "#A98F89", fontSize: 12 },
  typeTextActive: { color: COLORS.red, fontWeight: "800" },
  tagHeader: { flexDirection: "row", alignItems: "center", gap: 8 },
  tagRow: { flexDirection: "row", gap: 8, flexWrap: "wrap", marginTop: 4 },
  tag: {
    backgroundColor: "#F5E5E1",
    borderRadius: 16,
    paddingVertical: 5,
    paddingHorizontal: 12,
  },
  tagActive: { backgroundColor: COLORS.red },
  customTag: {
    borderWidth: 1,
    borderColor: "#D8A86B",
    backgroundColor: COLORS.roseLight,
  },
  tagText: { color: "#B46A65", fontSize: 12, fontWeight: "700" },
  tagTextActive: { color: "#FFF" },
  tagHint: { color: "#A8958E", fontSize: 11, marginTop: 2, lineHeight: 16 },
  tagCounter: { color: "#8D7D70", fontSize: 11, marginTop: 6 },
  customTagInputRow: { flexDirection: "row", gap: 8, marginTop: 7 },
  customTagInput: { flex: 1 },
  addTagButton: {
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 15,
    borderRadius: 6,
    backgroundColor: "#FFF3F1",
    borderWidth: 1,
    borderColor: COLORS.red,
  },
  addTagText: { color: COLORS.red, fontWeight: "800", fontSize: 12 },
  generateButton: {
    flexDirection: "row",
    alignSelf: "flex-start",
    gap: 6,
    marginTop: 8,
    paddingVertical: 5,
  },
  generateText: { color: COLORS.red, fontSize: 12, fontWeight: "800" },
  description: { minHeight: 72, textAlignVertical: "top" },
  pricingTitle: { color: COLORS.red, fontSize: 17, fontWeight: "900" },
  pricePreview: {
    color: COLORS.red,
    fontSize: 18,
    fontWeight: "900",
    marginTop: 12,
  },
  pricingHint: {
    color: "#8D7D70",
    fontSize: 12,
    lineHeight: 18,
    marginTop: 10,
  },
  agreementSummary: {
    marginTop: 14,
    padding: 14,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: "#E8D2CD",
    backgroundColor: "#FFF9F6",
  },
  agreementTitle: { color: COLORS.red, fontSize: 13, fontWeight: "900" },
  agreementCopy: { color: "#766B66", fontSize: 12, lineHeight: 17, marginTop: 5 },
  agreementButton: {
    alignSelf: "flex-start",
    marginTop: 10,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 7,
    backgroundColor: COLORS.red,
  },
  agreementButtonText: { color: "#FFF", fontSize: 12, fontWeight: "800" },
  agreementConfirmed: { color: "#4D8A61", fontSize: 12, fontWeight: "700", marginTop: 8 },
  agreementRequired: { color: "#B46A65", fontSize: 12, marginTop: 8 },
  agreementOverlay: { flex: 1, backgroundColor: "rgba(45, 35, 31, 0.55)", alignItems: "center", justifyContent: "center", padding: 16 },
  agreementModal: { width: "100%", maxWidth: 650, maxHeight: "92%", backgroundColor: "#FFFDF8", borderRadius: 16, overflow: "hidden" },
  agreementScroll: { padding: 18 },
  agreementModalHeading: { color: COLORS.red, fontSize: 19, fontWeight: "900", textAlign: "center" },
  agreementModalHint: { color: "#766B66", fontSize: 12, lineHeight: 17, textAlign: "center", marginVertical: 10 },
  confirmAgreement: { marginTop: 14, padding: 12, borderWidth: 1, borderColor: COLORS.red, borderRadius: 8, backgroundColor: "#FFF" },
  confirmAgreementActive: { backgroundColor: "#E8F3E9", borderColor: "#5A986A" },
  confirmAgreementText: { color: COLORS.red, textAlign: "center", fontWeight: "800" },
  closeAgreement: { alignSelf: "center", paddingVertical: 12, paddingHorizontal: 22 },
  closeAgreementText: { color: "#766B66", fontWeight: "800" },
  submit: {
    alignSelf: "flex-end",
    backgroundColor: COLORS.red,
    borderRadius: 7,
    paddingVertical: 10,
    paddingHorizontal: 25,
    marginTop: 12,
  },
  submitText: { color: "#FFF", fontWeight: "800" },
  auctionBox: {
    marginTop: 10,
    marginBottom: 6,
    padding: 14,
    backgroundColor: "#FFF8F6",
    borderRadius: 10,
    borderWidth: 1,
    borderColor: "#F5C6CB",
  },
  auctionHeaderTitle: {
    fontSize: 13,
    fontWeight: "800",
    color: COLORS.red,
    letterSpacing: 0.5,
    marginBottom: 10,
  },
  dateError: { color: "#B94B50", fontSize: 12, fontWeight: "700", marginBottom: 8 },
});
