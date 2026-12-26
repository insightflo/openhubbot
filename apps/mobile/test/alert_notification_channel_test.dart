import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:peers_bridge_mobile/services/notification_service.dart';

/// Android keeps whichever settings a channel was first created with, so the
/// Kotlin and Dart definitions must stay identical.
void main() {
  final kotlin = File(
    'android/app/src/main/kotlin/si/insightflo/peers_bridge_mobile/'
    'AlertNotificationChannel.kt',
  ).readAsStringSync();

  String constant(String name) =>
      RegExp('const val $name = "([^"]+)"').firstMatch(kotlin)!.group(1)!;

  test('Dart and Kotlin describe the same alert channel', () {
    expect(NotificationService.alertChannelId, constant('ID'));
    expect(NotificationService.alertChannelName, constant('NAME'));
    expect(NotificationService.alertChannelDescription, constant('DESCRIPTION'));
    final pattern = RegExp(r'longArrayOf\(([^)]*)\)').firstMatch(kotlin)!;
    expect(
      pattern
          .group(1)!
          .split(',')
          .map((ms) => int.parse(ms.trim().replaceAll('L', ''))),
      NotificationService.alertVibrationPattern,
    );
  });

  test('the channel vibrates and does not reuse the silent old id', () {
    expect(kotlin, contains('enableVibration(true)'));
    expect(NotificationService.alertChannelId, isNot(constant('LEGACY_ID')));
  });
}
