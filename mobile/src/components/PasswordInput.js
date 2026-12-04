import { useState } from 'react';
import { StyleSheet, TextInput, TouchableOpacity, View } from 'react-native';
import { colors } from '../theme/styles';
import { splitMargins, TOGGLE_WIDTH, toggleLabel } from '../utils/passwordField';

export default function PasswordInput({ style, ...props }) {
  const [visible, setVisible] = useState(false);
  const [outer, inner] = splitMargins(StyleSheet.flatten(style));
  const label = toggleLabel(visible);
  return (
    <View style={outer}>
      <TextInput
        autoCapitalize="none" autoCorrect={false} {...props}
        style={[inner, { paddingRight: TOGGLE_WIDTH }]} secureTextEntry={!visible}
      />
      <TouchableOpacity
        style={styles.toggle} onPress={() => setVisible((v) => !v)} hitSlop={6}
        accessibilityRole="button" accessibilityLabel={label}
      >
        <Eye crossed={visible} />
      </TouchableOpacity>
    </View>
  );
}

function Eye({ crossed }) {
  return (
    <View style={styles.eye} pointerEvents="none">
      <View style={styles.lid} />
      <View style={styles.pupil} />
      {crossed ? <View style={styles.slash} /> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  toggle: {
    position: 'absolute', top: 0, bottom: 0, right: 0, width: TOGGLE_WIDTH,
    alignItems: 'center', justifyContent: 'center',
  },
  eye: { width: 24, height: 24, alignItems: 'center', justifyContent: 'center' },

  lid: {
    position: 'absolute', width: 15, height: 15, borderWidth: 2, borderColor: colors.textMuted,
    borderTopLeftRadius: 13, borderBottomRightRadius: 13, transform: [{ rotate: '45deg' }],
  },
  pupil: { width: 6, height: 6, borderRadius: 3, backgroundColor: colors.textMuted },
  slash: {
    position: 'absolute', width: 24, height: 2, borderRadius: 1, backgroundColor: colors.textMuted,
    transform: [{ rotate: '45deg' }],
  },
});
