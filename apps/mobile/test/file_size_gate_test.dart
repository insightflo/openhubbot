import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Matches `MAX_MODULE_LINES` in `tests/test_dashboard_build.py`.
const int kMaxModuleLines = 2500;

/// Ratchet baseline for files already over [kMaxModuleLines]: exact line counts.
/// Never raise a cap. Lower it when a file shrinks, and drop the entry once the
/// file is at or under [kMaxModuleLines].
const Map<String, int> kLegacyLineCaps = <String, int>{
  'lib/models/hub_models.dart': 8354,
  'lib/state/hub_controller.dart': 8018,
  'lib/screens/peers_tab.dart': 6042,
  'lib/screens/board_tab.dart': 5773,
  'lib/services/demo_hub_client.dart': 4962,
  'lib/screens/chat_room_screen.dart': 5810,
  'lib/screens/chats_tab.dart': 3700,
  'lib/screens/home_shell.dart': 4101,
  'lib/screens/hubs_tab.dart': 4520,
  'lib/screens/bot_schedule_view.dart': 3579,
  'lib/screens/chat_room/chat_room_sheets.dart': 3664,
  'lib/screens/hubbot_ops_sheet.dart': 3633,
  'lib/screens/chat_room/chat_room_timeline.dart': 3579,
  'lib/services/hub_api_client.dart': 3257,
  'lib/screens/chat_room/chat_room_inspector_sheet.dart': 2833,
  'lib/screens/chat_room/chat_room_banners_and_chrome.dart': 2700,
  'lib/widgets/bot_avatar.dart': 2663,
  'lib/widgets/chat_visual_blocks.dart': 2653,
  'lib/screens/hubbot_settings_sheet.dart': 2527,
};

void main() {
  test('lib/ Dart files stay within their line caps', () {
    final violations = <String>[];
    final files = Directory('lib')
        .listSync(recursive: true)
        .whereType<File>()
        .where((file) => file.path.endsWith('.dart'));

    for (final file in files) {
      final path = file.path.replaceAll(r'\', '/');
      final lines = file.readAsLinesSync().length;
      final cap = kLegacyLineCaps[path] ?? kMaxModuleLines;
      if (lines > cap) violations.add('$path: $lines lines (cap $cap)');
    }

    expect(
      violations,
      isEmpty,
      reason: 'Split the file instead of growing it:\n${violations.join('\n')}',
    );
  });
}
