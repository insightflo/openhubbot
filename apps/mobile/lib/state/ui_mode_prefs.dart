import 'package:shared_preferences/shared_preferences.dart';

import 'hub_controller.dart' show HubUiMode;

/// Returns the stored UI mode, deciding and persisting it once when absent.
///
/// Installs with any prior hub or `peers_bridge.*` state become advanced so no
/// tool disappears on upgrade; brand-new installs become simple. Both are
/// persisted: otherwise a new user's first hub would flip them to advanced on
/// the next launch.
Future<HubUiMode> loadUiMode(
  SharedPreferences prefs, {
  required String key,
  required bool hasHub,
}) async {
  var raw = prefs.getString(key);
  if (!prefs.containsKey(key)) {
    final existing =
        hasHub || prefs.getKeys().any((k) => k.startsWith('peers_bridge.'));
    raw = existing ? 'advanced' : 'simple';
    await prefs.setString(key, raw);
  }
  return raw == 'advanced' ? HubUiMode.advanced : HubUiMode.simple;
}
