import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';

class NotificationService {
  NotificationService._();
  static final NotificationService instance = NotificationService._();

  final FlutterLocalNotificationsPlugin _plugin =
      FlutterLocalNotificationsPlugin();
  final StreamController<String> _tapController =
      StreamController<String>.broadcast();
  bool _initialized = false;

  /// Same channel and values as Kotlin's `AlertNotificationChannel`, which
  /// creates it first. Android keeps the settings a channel was created with, so
  /// changing them needs a new id on both sides.
  static const String alertChannelId = 'peers_bridge_alerts_v2';
  static const String alertChannelName = 'OpenHubBot 알림';
  static const String alertChannelDescription = '결정, 장애, 봇 답장 알림';
  static const List<int> alertVibrationPattern = [0, 250, 250, 250];
  int _nextId = 1000;
  String? _pendingLaunchPayload;

  Stream<String> get onNotificationTap => _tapController.stream;

  void _handlePayload(String? raw) {
    final payload = raw?.trim();
    if (payload == null || payload.isEmpty) return;
    if (_tapController.hasListener) {
      _tapController.add(payload);
    } else {
      _pendingLaunchPayload = payload;
    }
  }

  /// Returns and clears any payload that launched the app from a notification.
  String? consumePendingPayload() {
    final payload = _pendingLaunchPayload;
    _pendingLaunchPayload = null;
    return payload;
  }

  /// Simulates a user tapping a notification with [payload] (used in tests).
  @visibleForTesting
  void dispatchTapForTest(String payload) => _handlePayload(payload);

  Future<void> init() async {
    if (_initialized || kIsWeb) return;
    try {
      const androidSettings =
          AndroidInitializationSettings('@mipmap/ic_launcher');
      const iosSettings = DarwinInitializationSettings(
        requestAlertPermission: false,
        requestBadgePermission: false,
        requestSoundPermission: false,
      );
      const settings = InitializationSettings(
        android: androidSettings,
        iOS: iosSettings,
      );
      await _plugin.initialize(
        settings,
        onDidReceiveNotificationResponse: (response) {
          _handlePayload(response.payload);
        },
      );
      final launchDetails = await _plugin.getNotificationAppLaunchDetails();
      if (launchDetails?.didNotificationLaunchApp == true) {
        final payload = launchDetails?.notificationResponse?.payload?.trim();
        if (payload != null && payload.isNotEmpty) {
          _pendingLaunchPayload = payload;
        }
      }
      _initialized = true;
    } catch (_) {
      // Gracefully ignore in widget tests or headless platforms.
    }
  }

  Future<bool> requestPermission() async {
    await init();
    if (!_initialized) return true;
    try {
      final androidImpl = _plugin.resolvePlatformSpecificImplementation<
          AndroidFlutterLocalNotificationsPlugin>();
      final androidOk = await androidImpl?.requestNotificationsPermission();

      final iosImpl = _plugin.resolvePlatformSpecificImplementation<
          IOSFlutterLocalNotificationsPlugin>();
      final iosOk = await iosImpl?.requestPermissions(
        alert: true,
        badge: true,
        sound: true,
      );
      return (androidOk ?? true) && (iosOk ?? true);
    } catch (_) {
      return false;
    }
  }

  Future<void> showAlert({
    required String title,
    required String body,
    String? payload,
    int? id,
    String? tag,
  }) async {
    await init();
    if (!_initialized) return;
    try {
      final cleanTag = tag?.trim();
      final androidDetails = AndroidNotificationDetails(
        alertChannelId,
        alertChannelName,
        channelDescription: alertChannelDescription,
        importance: Importance.high,
        priority: Priority.high,
        playSound: true,
        enableVibration: true,
        vibrationPattern: Int64List.fromList(alertVibrationPattern),
        tag: (cleanTag != null && cleanTag.isNotEmpty) ? cleanTag : null,
      );
      const iosDetails = DarwinNotificationDetails();
      final details = NotificationDetails(
        android: androidDetails,
        iOS: iosDetails,
      );
      await _plugin.show(
        id ?? _nextId++,
        title,
        body,
        details,
        payload: payload,
      );
    } catch (_) {}
  }
}
