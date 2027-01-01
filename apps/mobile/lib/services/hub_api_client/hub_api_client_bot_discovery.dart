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
}
