import { Text, TextInput } from '@/components/Typography';
import { purchaseRequest } from '@/services/purchases';
import { RotateCcw, ShieldAlert } from 'lucide-react-native';
import { useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';

export default function ArtworkTakedownButton({ artworkId, onComplete, repost = false }: {
  artworkId: number;
  onComplete: () => void;
  repost?: boolean;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reason, setReason] = useState('');

  const submit = async () => {
    if (busy || (!repost && !reason.trim())) return;
    setBusy(true);
    setError('');
    try {
      await purchaseRequest(`users/artworks/${artworkId}/${repost ? 'repost' : 'takedown'}/`, 'POST',
        repost ? undefined : { reason: reason.trim() });
      onComplete();
    } catch (error) {
      setError(error instanceof Error ? error.message : repost ? 'Unable to repost this artwork.' : 'Unable to take down this post.');
    } finally {
      setBusy(false);
    }
  };

  if (!confirming) return (
    <Pressable accessibilityRole="button" accessibilityState={{ expanded: false }} style={[styles.button, repost ? styles.cancel : styles.trigger, styles.start]}
      onPress={() => setConfirming(true)}>
      {repost ? <RotateCcw size={17} color="#3A2D2A" /> : <ShieldAlert size={17} color="#A74646" />}
      <Text style={repost ? styles.title : styles.dangerText}>{repost ? 'Repost artwork' : 'Take down post'}</Text>
    </Pressable>
  );

  const disabled = busy || (!repost && !reason.trim());
  return <View style={styles.panel}>
    <View style={styles.heading}>
      {repost ? <RotateCcw size={20} color="#3A2D2A" /> : <ShieldAlert size={20} color="#A74646" />}
      <Text style={styles.title}>{repost ? 'Repost this artwork?' : 'Take down this post?'}</Text>
    </View>
    {repost ? <Text style={styles.description}>This restores the artwork and notifies the artist.</Text> : <>
    <Text style={styles.description}>This removes the post from public listings. The artist and existing license holders will receive the reason you enter.</Text>
    <Text style={styles.title}>Reason for takedown</Text>
    <TextInput accessibilityLabel="Reason for takedown" multiline maxLength={500} editable={!busy}
      value={reason} onChangeText={setReason} placeholder="Explain why this post is being removed"
      placeholderTextColor="#806F67" style={styles.input} />
    <Text style={styles.count}>{reason.length}/500</Text>
    </>}
    {!!error && <Text accessibilityRole="alert" style={styles.dangerText}>{error}</Text>}
    <View style={styles.actions}>
      <Pressable accessibilityRole="button" disabled={busy} style={[styles.button, styles.cancel]}
        onPress={() => { setConfirming(false); setReason(''); setError(''); }}>
        <Text style={styles.title}>Cancel</Text>
      </Pressable>
      <Pressable accessibilityRole="button" accessibilityState={{ disabled }} disabled={disabled}
        style={[styles.button, styles.confirm, repost && styles.restore, disabled && styles.disabled]} onPress={() => void submit()}>
        <Text style={styles.confirmText}>{repost ? (busy ? 'Reposting…' : 'Confirm repost') : (busy ? 'Taking down…' : 'Confirm takedown')}</Text>
      </Pressable>
    </View>
  </View>;
}

const styles = StyleSheet.create({
  panel: { alignSelf: 'stretch', gap: 10, padding: 16, borderWidth: 1, borderColor: '#EACDC7', borderRadius: 12, backgroundColor: '#FFF8F6' },
  heading: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  title: { color: '#3A2D2A', fontWeight: '700' },
  description: { color: '#65534C', lineHeight: 21 },
  input: { minHeight: 96, padding: 12, textAlignVertical: 'top', color: '#3A2D2A', backgroundColor: '#FFF', borderColor: '#DBBDB5', borderWidth: 1, borderRadius: 8 },
  count: { alignSelf: 'flex-end', color: '#65534C', fontSize: 12 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 8 },
  button: { minHeight: 44, flexDirection: 'row', gap: 8, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 14, borderRadius: 8 },
  start: { alignSelf: 'flex-start' },
  trigger: { borderWidth: 1, borderColor: '#EACDC7', backgroundColor: '#FFF8F6' },
  cancel: { borderWidth: 1, borderColor: '#DBBDB5', backgroundColor: '#FFF' },
  confirm: { backgroundColor: '#A74646' },
  restore: { backgroundColor: '#4E6D59' },
  disabled: { opacity: 0.55 },
  dangerText: { color: '#A74646', fontWeight: '700' },
  confirmText: { color: '#FFF', fontWeight: '700' },
});
