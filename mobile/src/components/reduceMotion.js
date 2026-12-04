import { AccessibilityInfo } from 'react-native';

let reduce = false;
AccessibilityInfo.isReduceMotionEnabled?.().then((value) => { reduce = !!value; }).catch(() => {});
AccessibilityInfo.addEventListener?.('reduceMotionChanged', (value) => { reduce = !!value; });

export default function reduceMotion() {
  return reduce;
}
