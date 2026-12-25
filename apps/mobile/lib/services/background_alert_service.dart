import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import '../state/notify_policy.dart';

class AppPermissionStatus {
  const AppPermissionStatus({
    required this.notificationsGranted,
    required this.micGranted,
    required this.batteryOptimizationIgnored,
    required this.backgroundServiceRunning,
    this.backgroundAlertState = BackgroundAlertState.stopped,
    this.backgroundAlertLastConnectedAtMs = 0,
    this.backgroundAlertLastError = '',
  });

  final bool notificationsGranted;
  final bool micGranted;
  final bool batteryOptimizationIgnored;
  final bool backgroundServiceRunning;
  final BackgroundAlertState backgroundAlertState;
  final int backgroundAlertLastConnectedAtMs;
  final String backgroundAlertLastError;

  factory AppPermissionStatus.fromMap(Map<Object?, Object?> map) {
    return AppPermissionStatus(
      notificationsGranted: map['notificationsGranted'] == true,
      micGranted: map['micGranted'] == true,
      batteryOptimizationIgnored: map['batteryOptimizationIgnored'] == true,
      backgroundServiceRunning: map['backgroundServiceRunning'] == true,
      backgroundAlertState: BackgroundAlertState.fromWire(
        map['backgroundAlertState'],
      ),
      backgroundAlertLastConnectedAtMs:
          (map['backgroundAlertLastConnectedAtMs'] as num?)?.toInt() ?? 0,
      backgroundAlertLastError: (map['backgroundAlertLastError'] ?? '')
          .toString()
          .trim(),
    );
  }
}

class BackgroundAlertService {
  BackgroundAlertService({MethodChannel? channel, bool? isAndroidOverride})
    : _channel = channel ?? const MethodChannel(channelName),
      _isAndroidOverride = isAndroidOverride {
    if (_isAndroid) {
      _channel.setMethodCallHandler(_handleNativeCall);
    }
  }

  static const channelName = 'si.insightflo.peers_bridge/bg_alerts';

  final MethodChannel _channel;
  final bool? _isAndroidOverride;
  final StreamController<String> _notificationTapController =
      StreamController<String>.broadcast();
  final StreamController<BackgroundAlertStatus> _statusController =
      StreamController<BackgroundAlertStatus>.broadcast();

  Stream<String> get onNotificationTap => _notificationTapController.stream;
  Stream<BackgroundAlertStatus> get onStatusChanged => _statusController.stream;

  Future<void> _handleNativeCall(MethodCall call) async {
    if (call.method == 'onNotificationTap') {
      final payload = (call.arguments as String?)?.trim();
      if (payload != null && payload.isNotEmpty) {
        _notificationTapController.add(payload);
      }
    } else if (call.method == 'onStatusChanged') {
      final raw = call.arguments;
      if (raw is Map<Object?, Object?>) {
        _statusController.add(BackgroundAlertStatus.fromMap(raw));
      }
    }
  }

  Future<String?> consumePendingNotificationPayload() async {
    if (!_isAndroid) return null;
    try {
      final raw = await _channel.invokeMethod<String>(
        'consumePendingNotificationPayload',
      );
      final trimmed = raw?.trim();
      return (trimmed != null && trimmed.isNotEmpty) ? trimmed : null;
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  bool get _isAndroid =>
      _isAndroidOverride ??
      (!kIsWeb && defaultTargetPlatform == TargetPlatform.android);

  Future<bool> start({
    required String url,
    required String token,
    required String hubName,
    String? myPeerId,
    String? cfClientId,
    String? cfClientSecret,
    String? cookie,
    String? userAgent,
  }) async {
    if (!_isAndroid) return false;
    try {
      final result = await _channel.invokeMethod<bool>('start', {
        'url': url,
        'token': token,
        'hubName': hubName,
        'myPeerId': myPeerId ?? '',
        if (cfClientId != null && cfClientId.trim().isNotEmpty)
          'cfClientId': cfClientId.trim(),
        if (cfClientSecret != null && cfClientSecret.trim().isNotEmpty)
          'cfClientSecret': cfClientSecret.trim(),
        if (cookie != null && cookie.trim().isNotEmpty) 'cookie': cookie.trim(),
        if (userAgent != null && userAgent.trim().isNotEmpty)
          'userAgent': userAgent.trim(),
      });
      return result ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  Future<void> stop() async {
    if (!_isAndroid) return;
    try {
      await _channel.invokeMethod<void>('stop');
    } on MissingPluginException {
      return;
    } on PlatformException {
      return;
    }
  }

  Future<bool> isRunning() async {
    if (!_isAndroid) return false;
    try {
      return await _channel.invokeMethod<bool>('isRunning') ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  Future<BackgroundAlertStatus?> getStatus() async {
    if (!_isAndroid) return null;
    try {
      final raw = await _channel.invokeMethod<Object?>('getStatus');
      if (raw is! Map<Object?, Object?>) return null;
      return BackgroundAlertStatus.fromMap(raw);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  Future<int> getLastSeenMsgId() async {
    if (!_isAndroid) return 0;
    try {
      final raw = await _channel.invokeMethod<Object?>('getLastSeenMsgId');
      return raw is num ? raw.toInt() : 0;
    } on MissingPluginException {
      return 0;
    } on PlatformException {
      return 0;
    }
  }

  Future<void> setLastSeenMsgId(int msgId) async {
    if (!_isAndroid || msgId <= 0) return;
    try {
      await _channel.invokeMethod<void>('setLastSeenMsgId', {'msgId': msgId});
    } on MissingPluginException {
      return;
    } on PlatformException {
      return;
    }
  }

  Future<AppPermissionStatus?> getPermissionStatus() async {
    if (!_isAndroid) return null;
    try {
      final raw = await _channel.invokeMethod<Object?>('getPermissionStatus');
      if (raw is! Map<Object?, Object?>) return null;
      return AppPermissionStatus.fromMap(raw);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  Future<bool> openAppDetailsSettings() async {
    if (!_isAndroid) return false;
    try {
      return await _channel.invokeMethod<bool>('openAppDetailsSettings') ??
          false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  Future<bool> openNotificationSettings() async {
    if (!_isAndroid) return false;
    try {
      return await _channel.invokeMethod<bool>('openNotificationSettings') ??
          false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  Future<bool> openBatterySettings() async {
    if (!_isAndroid) return false;
    try {
      return await _channel.invokeMethod<bool>('openBatterySettings') ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }
}
