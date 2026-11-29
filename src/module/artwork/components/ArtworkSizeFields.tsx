import { Text, TextInput } from '@/components/Typography';
import { ChevronDown } from 'lucide-react-native';
import { useRef, useState, type ReactNode } from 'react';
import { Modal, Pressable, StyleSheet, View } from 'react-native';

type Props = {
  digital: boolean;
  medium: string;
  onMediumChange: (value: string) => void;
} & ({ dimensions: string; onDimensionsChange: (value: string) => void } | { dimensionFields: ReactNode });

export default function ArtworkSizeFields(props: Props) {
  const { digital, medium, onMediumChange } = props;
  return <View style={styles.fields}>
    {!digital && <View style={styles.field}>
      <Text style={styles.label}>Medium *</Text>
      <TextInput accessibilityLabel="Artwork medium" value={medium} onChangeText={onMediumChange} maxLength={120}
        placeholder="e.g. Acrylic on canvas" placeholderTextColor="#9B8E88" style={styles.input} />
    </View>}
    {'dimensionFields' in props ? props.dimensionFields : <View style={styles.field}>
      <Text style={styles.label}>Dimensions *</Text>
      <TextInput accessibilityLabel="Artwork dimensions" value={props.dimensions} onChangeText={props.onDimensionsChange} maxLength={120}
        placeholder={digital ? 'e.g. 2000 × 3000 px' : 'e.g. 30 × 40 cm'} placeholderTextColor="#9B8E88" style={styles.input} />
    </View>}
  </View>;
}

export const PHYSICAL_DIMENSION_UNITS = ['cm', 'mm', 'in'] as const;
export type PhysicalDimensionUnit = typeof PHYSICAL_DIMENSION_UNITS[number];

type DimensionProps = {
  height: string;
  width: string;
  unit: PhysicalDimensionUnit | 'px';
  onHeightChange: (value: string) => void;
  onWidthChange: (value: string) => void;
  onUnitChange: (unit: PhysicalDimensionUnit) => void;
};

export function ArtworkDimensionFields({ height, width, unit, onHeightChange, onWidthChange, onUnitChange }: DimensionProps) {
  const unitTrigger = useRef<View>(null);
  const [menuPosition, setMenuPosition] = useState<{ left: number; top: number; width: number } | null>(null);
  const showOptions = menuPosition !== null && unit !== 'px';
  const closeMenu = () => setMenuPosition(null);

  const openMenu = () => {
    unitTrigger.current?.measureInWindow((left, top, width, height) => {
      const menuHeight = PHYSICAL_DIMENSION_UNITS.length * UNIT_OPTION_HEIGHT + 2;
      const gap = 4;
      setMenuPosition({ left, width, top: top >= menuHeight + gap ? top - menuHeight - gap : top + height + gap });
    });
  };

  return <View style={styles.fields}>
    <Text style={styles.label}>Dimensions *</Text>
    <View style={styles.row}>
      <View style={styles.measurement}>
        <Text style={styles.label}>Height</Text>
        <TextInput accessibilityLabel="Artwork height" value={height} onChangeText={onHeightChange}
          inputMode={unit === 'px' ? 'numeric' : 'decimal'} maxLength={16} style={styles.input} />
      </View>
      <View style={styles.measurement}>
        <Text style={styles.label}>Width</Text>
        <TextInput accessibilityLabel="Artwork width" value={width} onChangeText={onWidthChange}
          inputMode={unit === 'px' ? 'numeric' : 'decimal'} maxLength={16} style={styles.input} />
      </View>
      {unit === 'px' ? <Text style={styles.pixelUnit}>px</Text> : <View style={styles.unitField}>
        <Text style={styles.label}>Unit</Text>
        <Pressable ref={unitTrigger} accessibilityRole="button" accessibilityLabel={`Artwork unit, ${unit}`}
          accessibilityState={{ expanded: showOptions }} onPress={openMenu}
          style={[styles.input, styles.unitControl]}>
          <Text>{unit}</Text>
          <ChevronDown size={16} color="#674B40" />
        </Pressable>
      </View>}
    </View>
    {showOptions && <Modal transparent statusBarTranslucent onRequestClose={closeMenu}>
      <View style={styles.overlay}>
        <Pressable accessibilityLabel="Close unit menu" onPress={closeMenu} style={StyleSheet.absoluteFill} />
        <View style={[styles.unitMenu, menuPosition]}>
          {PHYSICAL_DIMENSION_UNITS.map(choice => (
            <Pressable key={choice} accessibilityRole="radio" accessibilityState={{ checked: unit === choice }}
              onPress={() => { onUnitChange(choice); closeMenu(); }}
              style={[styles.unitOption, unit === choice && styles.selectedUnit]}>
              <Text style={styles.label}>{choice}</Text>
            </Pressable>
          ))}
        </View>
      </View>
    </Modal>}
  </View>;
}

const UNIT_OPTION_HEIGHT = 44;

const styles = StyleSheet.create({
  fields: { gap: 12 },
  field: { gap: 6 },
  row: { flexDirection: 'row', gap: 8 },
  measurement: { flex: 1, minWidth: 0, gap: 6 },
  unitField: { width: 80, gap: 6 },
  pixelUnit: { alignSelf: 'flex-end', marginBottom: 12, color: '#674B40' },
  unitControl: { flexDirection: 'row', gap: 4, alignItems: 'center', justifyContent: 'space-between' },
  overlay: { flex: 1 },
  unitMenu: { position: 'absolute', borderWidth: 1, borderColor: '#E4D3CB', borderRadius: 8, backgroundColor: '#FFF', overflow: 'hidden' },
  unitOption: { height: UNIT_OPTION_HEIGHT, justifyContent: 'center', paddingHorizontal: 12 },
  selectedUnit: { backgroundColor: '#F5E8E0' },
  label: { color: '#674B40', fontSize: 14, fontWeight: '600' },
  input: { minHeight: 44, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 8, borderWidth: 1, borderColor: '#E4D3CB', backgroundColor: '#FFF', color: '#3A2D2A' },
});
