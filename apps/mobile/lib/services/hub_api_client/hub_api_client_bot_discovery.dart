part of '../hub_api_client.dart';

/// Which bot is this, and how does it connect (`/api/bot-discovery`).
extension HubApiClientBotDiscovery on HubApiClient {
  /// Registers nothing. `null` when the hub does not know the question.
  Future<BotDiscovery?> discoverBot({
    String reply = '',
    Map<String, String> answers = const <String, String>{},
    required String lang,
  }) async => BotDiscovery.tryParse(
    await _requestJson(
      'POST',
      '/api/bot-discovery',
      body: {'reply': reply, 'answers': answers, 'lang': lang},
    ),
  );

  /// The command that connects one registered bot from its own computer. It
  /// works once, for [minutes], and holds no token. [again] replaces a command
  /// made before, also when the bot has connected with it in the meantime.
  Future<({String command, int minutes})> createConnectCommand(
    String peerId, {
    required String lang,
    String adapterKind = 'cli_sse',
    bool again = false,
    bool? reconnect,
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/peers/${Uri.encodeComponent(peerId)}/pairing',
      body: {
        'adapter_kind': adapterKind,
        'lang': lang,
        'reconnect': reconnect ?? again,
      },
    );
    final command = (data['connect_command'] ?? '').toString();
    final seconds = data['expires_in_sec'];
    if (command.isEmpty) throw HubApiException('no connect_command');
    return (
      command: command,
      minutes: seconds is num ? (seconds / 60).floor() : 30,
    );
  }
}
