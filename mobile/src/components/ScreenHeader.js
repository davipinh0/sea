import React from 'react';
import { View, Text, TouchableOpacity } from 'react-native';
import { screenStyles } from '../theme/styles';

export default function ScreenHeader({ title, onBack, right }) {
  return (
    <View style={screenStyles.header}>
      <TouchableOpacity style={screenStyles.backBtn} onPress={onBack}>
        <Text style={screenStyles.backText}>{'<'}</Text>
      </TouchableOpacity>
      <Text style={screenStyles.headerTitle}>{title}</Text>
      {right || <View style={{ width: 32 }} />}
    </View>
  );
}
