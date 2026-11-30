import { Image, StyleSheet, View, type StyleProp, type ViewStyle } from 'react-native';

import { useColors } from '@/lib/theme';

const MARK = require('../../../assets/logo.png') as number;
/** Width / height of the mark in assets/logo.png. */
const MARK_RATIO = 107 / 96;
/** Tile colour of the brand mark, the same in both themes (matches the app icon). */
const TILE_COLOR = '#0B0B0D';

export type AppLogoProps = {
  /** Tile side in points. */
  size?: number;
  style?: StyleProp<ViewStyle>;
};

/** The app's brand mark: the white "N" on a black rounded tile, like the app icon. */
export function AppLogo({ size = 60, style }: AppLogoProps) {
  const c = useColors();
  const markHeight = size * 0.5;
  return (
    <View
      accessibilityRole="image"
      style={[
        styles.tile,
        {
          width: size,
          height: size,
          borderRadius: size * 0.3,
          // In the dark theme the black tile needs an edge to stand off the background.
          borderColor: c.scheme === 'dark' ? c.border : 'transparent',
        },
        style,
      ]}
    >
      <Image
        source={MARK}
        style={{ width: markHeight * MARK_RATIO, height: markHeight }}
        resizeMode="contain"
      />
    </View>
  );
}

const styles = StyleSheet.create({
  tile: {
    backgroundColor: TILE_COLOR,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
