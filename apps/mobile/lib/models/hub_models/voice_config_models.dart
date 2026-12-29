part of '../hub_models.dart';

/// Voice STT & TTS capability returned by `GET /api/voice/config`.
class VoiceSttConfig {
  const VoiceSttConfig({
    this.provider = 'none',
    this.directSttEnabled = false,
    this.directProvider = 'deepgram',
    this.directApiKeySet = false,
    this.directApiKeyHint = '',
    this.directModel = 'nova-3',
    this.tinyAsrState = '',
    this.ttsProvider = 'device',
    this.ttsEnabled = false,
    this.ttsApiKeySet = false,
    this.ttsApiKeyHint = '',
    this.ttsReusingSttKey = false,
    this.ttsModel = '',
    this.ttsVoice = '',
    this.livekitEnabled = false,
    this.workerOnline = false,
    this.url = '',
    this.model = 'deepgram/nova-3',
    this.language = 'ko',
    this.agentName = 'peers-stt',
    this.apiKeySet = false,
    this.apiSecretSet = false,
    this.apiKeyHint = '',
    this.source = 'none',
    bool? callEnabled,
  }) : _callEnabled = callEnabled;

  final String
  provider; // 'deepgram' | 'elevenlabs' | 'openai' | 'groq' | 'cohere' | 'tinyasr' | 'livekit' | 'none'
  final bool directSttEnabled;
  final String
  directProvider; // 'deepgram' | 'elevenlabs' | 'openai' | 'groq' | 'cohere' | 'tinyasr'
  final bool directApiKeySet;
  final String directApiKeyHint;
  final String directModel;

  /// TinyASR on the hub: 'ready' | 'missing' | 'downloading' | 'failed' |
  /// 'no_program', or empty on a hub that does not know it.
  final String tinyAsrState;
  final String
  ttsProvider; // 'device' | 'openai' | 'elevenlabs' | 'google' | 'deepgram'
  final bool ttsEnabled;
  final bool ttsApiKeySet;
  final String ttsApiKeyHint;
  final bool ttsReusingSttKey;
  final String ttsModel;
  final String ttsVoice;
  final bool livekitEnabled;

  /// Explicit `call_enabled` flag from the hub, or `null` when the hub did
  /// not send it. Calling then simply follows LiveKit enablement.
  final bool? _callEnabled;
  final bool workerOnline;
  final String url;
  final String model;
  final String language;
  final String agentName;
  final bool apiKeySet;
  final bool apiSecretSet;
  final String apiKeyHint;
  final String source;

  bool get hasCloudStt => directSttEnabled || livekitEnabled;

  /// Whether voice calling is enabled for this hub. Honors an explicit
  /// `call_enabled` flag when the hub sends one and otherwise defaults to
  /// [livekitEnabled], so unconfigured hubs report calling disabled.
  bool get callEnabled => _callEnabled ?? livekitEnabled;

  String get shortLabel {
    final p = provider != 'none'
        ? provider
        : (directSttEnabled
              ? directProvider
              : (livekitEnabled ? 'livekit' : 'none'));
    switch (p) {
      case 'deepgram':
        return 'Nova-3';
      case 'elevenlabs':
        return 'Scribe';
      case 'groq':
        return 'Groq';
      case 'openai':
        return 'Whisper';
      case 'cohere':
        return 'Cohere';
      case 'tinyasr':
        return 'TinyASR';
      case 'livekit':
        final m = model.toLowerCase();
        if (m.startsWith('elevenlabs/') || m.startsWith('scribe_')) {
          return 'Scribe';
        }
        return 'Nova-3';
      default:
        return '기본';
    }
  }

  String get ttsShortLabel {
    switch (ttsProvider) {
      case 'openai':
        return 'OpenAI TTS';
      case 'elevenlabs':
        return 'ElevenLabs';
      case 'google':
        return 'Google TTS';
      case 'deepgram':
        return 'Deepgram Aura';
      default:
        return '내장 TTS';
    }
  }

  factory VoiceSttConfig.fromJson(Map<String, dynamic> json) {
    final directEnabled = json['direct_stt_enabled'] == true;
    final lkEnabled = json['livekit_enabled'] == true;
    final rawCallEnabled = json['call_enabled'];
    final directProv = _stringOrNull(json['direct_provider']) ?? 'deepgram';
    final rawProv = _stringOrNull(json['provider']);
    final resolvedProv =
        rawProv ??
        (directEnabled ? directProv : (lkEnabled ? 'livekit' : 'none'));
    return VoiceSttConfig(
      provider: resolvedProv,
      directSttEnabled: directEnabled,
      directProvider: directProv,
      directApiKeySet: json['direct_api_key_set'] == true,
      directApiKeyHint: _stringOrNull(json['direct_api_key_hint']) ?? '',
      directModel: _stringOrNull(json['direct_model']) ?? 'nova-3',
      tinyAsrState: json['tinyasr'] is Map
          ? _stringOrNull((json['tinyasr'] as Map)['state']) ?? ''
          : '',
      ttsProvider: _stringOrNull(json['tts_provider']) ?? 'device',
      ttsEnabled: json['tts_enabled'] == true,
      ttsApiKeySet: json['tts_api_key_set'] == true,
      ttsApiKeyHint: _stringOrNull(json['tts_api_key_hint']) ?? '',
      ttsReusingSttKey: json['tts_reusing_stt_key'] == true,
      ttsModel: _stringOrNull(json['tts_model']) ?? '',
      ttsVoice: _stringOrNull(json['tts_voice']) ?? '',
      livekitEnabled: lkEnabled,
      callEnabled: rawCallEnabled is bool ? rawCallEnabled : null,
      workerOnline: json['worker_online'] == true,
      url: _stringOrNull(json['url']) ?? '',
      model: _stringOrNull(json['model']) ?? 'deepgram/nova-3',
      language: _stringOrNull(json['language']) ?? 'ko',
      agentName: _stringOrNull(json['agent_name']) ?? 'peers-stt',
      apiKeySet: json['api_key_set'] == true,
      apiSecretSet: json['api_secret_set'] == true,
      apiKeyHint: _stringOrNull(json['api_key_hint']) ?? '',
      source: _stringOrNull(json['source']) ?? 'none',
    );
  }
}

/// Diagnostic result returned by `POST /api/voice/test`.
class VoiceTestResult {
  const VoiceTestResult({
    required this.ok,
    this.serverAuthOk = false,
    this.workerOnline = false,
    this.provider = '',
    this.latencyMs = 0,
    this.agentName = 'peers-stt',
    this.model = 'deepgram/nova-3',
    this.detail = '',
  });

  final bool ok;
  final bool serverAuthOk;
  final bool workerOnline;
  final String provider;
  final int latencyMs;
  final String agentName;
  final String model;
  final String detail;

  factory VoiceTestResult.fromJson(Map<String, dynamic> json) =>
      VoiceTestResult(
        ok: json['ok'] == true,
        serverAuthOk: json['server_auth_ok'] == true,
        workerOnline: json['worker_online'] == true,
        provider: _stringOrNull(json['provider']) ?? '',
        latencyMs: (json['latency_ms'] as num?)?.toInt() ?? 0,
        agentName: _stringOrNull(json['agent_name']) ?? 'peers-stt',
        model: _stringOrNull(json['model']) ?? 'deepgram/nova-3',
        detail: _stringOrNull(json['detail']) ?? '',
      );
}
