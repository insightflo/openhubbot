part of '../hub_api_client.dart';

/// FCM push registration and capabilities endpoints (`/api/push/*`).
extension HubApiClientFcmExt on HubApiClient {
  /// Queries `GET /api/push/capabilities`.
  ///
  /// Older hubs without push capabilities (404/405/501) or network errors
  /// degrade quietly to `null`.
  Future<PushCapabilities?> fetchPushCapabilities() async {
    try {
      final data = await _requestJson('GET', '/api/push/capabilities');
      return PushCapabilities.fromJson(data);
    } catch (_) {
      return null;
    }
  }

  /// Registers or refreshes this device's FCM token (`POST /api/push/fcm/register`).
  ///
  /// Returns `null` on older hubs or when FCM is disabled/unavailable.
  Future<FcmRegistrationResult?> registerFcmToken({
    required String deviceId,
    required String token,
    String platform = 'android',
    String appVersion = '',
    String label = '',
    String privacyMode = 'minimal',
  }) async {
    final cleanDeviceId = deviceId.trim();
    final cleanToken = token.trim();
    if (cleanDeviceId.isEmpty || cleanToken.isEmpty) return null;
    final cleanPrivacy = privacyMode.trim().toLowerCase() == 'preview'
        ? 'preview'
        : 'minimal';
    try {
      final data = await _requestJson(
        'POST',
        '/api/push/fcm/register',
        body: <String, dynamic>{
          'device_id': cleanDeviceId,
          'token': cleanToken,
          'platform': platform.trim().isEmpty ? 'android' : platform.trim(),
          'app_version': appVersion.trim(),
          'label': label.trim(),
          'privacy_mode': cleanPrivacy,
        },
      );
      return FcmRegistrationResult.fromJson(data);
    } catch (_) {
      return null;
    }
  }

  /// Revokes this device's FCM token (`DELETE /api/push/fcm/register`).
  ///
  /// Sends `device_id` and/or `token` in the JSON body and degrades quietly to
  /// `false` on older hubs or transient network failures.
  Future<bool> unregisterFcmToken({String? deviceId, String? token}) async {
    final cleanDeviceId = deviceId?.trim() ?? '';
    final cleanToken = token?.trim() ?? '';
    if (cleanDeviceId.isEmpty && cleanToken.isEmpty) return false;
    final body = <String, dynamic>{
      if (cleanDeviceId.isNotEmpty) 'device_id': cleanDeviceId,
      if (cleanToken.isNotEmpty) 'token': cleanToken,
    };
    try {
      final data = await _requestJson(
        'DELETE',
        '/api/push/fcm/register',
        body: body,
      );
      return data['ok'] != false;
    } catch (_) {
      return false;
    }
  }
}

/// Push transport capabilities reported by `GET /api/push/capabilities`.
class PushCapabilities {
  const PushCapabilities({
    this.webPushEnabled = false,
    this.webPushCount = 0,
    this.fcmEnabled = false,
    this.fcmProjectId,
    this.fcmActiveDevices = 0,
  });

  final bool webPushEnabled;
  final int webPushCount;
  final bool fcmEnabled;
  final String? fcmProjectId;
  final int fcmActiveDevices;

  factory PushCapabilities.fromJson(Map<String, dynamic> json) {
    final webPush = json['web_push'];
    final fcm = json['fcm'];
    final webMap = webPush is Map<String, dynamic>
        ? webPush
        : (webPush is Map
              ? Map<String, dynamic>.from(webPush)
              : const <String, dynamic>{});
    final fcmMap = fcm is Map<String, dynamic>
        ? fcm
        : (fcm is Map
              ? Map<String, dynamic>.from(fcm)
              : const <String, dynamic>{});
    final rawProjectId = fcmMap['project_id']?.toString().trim() ?? '';
    return PushCapabilities(
      webPushEnabled: webMap['enabled'] == true,
      webPushCount: (webMap['count'] as num?)?.toInt() ?? 0,
      fcmEnabled: fcmMap['enabled'] == true,
      fcmProjectId: rawProjectId.isEmpty ? null : rawProjectId,
      fcmActiveDevices: (fcmMap['active_devices'] as num?)?.toInt() ?? 0,
    );
  }
}

/// Registration response returned by `POST /api/push/fcm/register`.
class FcmRegistrationResult {
  const FcmRegistrationResult({
    required this.ok,
    this.id,
    this.activeDevices = 0,
    this.privacyMode = 'minimal',
  });

  final bool ok;
  final int? id;
  final int activeDevices;
  final String privacyMode;

  factory FcmRegistrationResult.fromJson(Map<String, dynamic> json) {
    final rawPrivacy = json['privacy_mode']?.toString().trim().toLowerCase();
    return FcmRegistrationResult(
      ok: json['ok'] == true,
      id: (json['id'] as num?)?.toInt(),
      activeDevices: (json['active_devices'] as num?)?.toInt() ?? 0,
      privacyMode: rawPrivacy == 'preview' ? 'preview' : 'minimal',
    );
  }
}
