part of '../hub_controller.dart';

extension HubControllerBotDiscoveryExt on HubController {
  /// `null` when there is no hub to ask: the demo, or one that is too old.
  Future<BotDiscovery?> discoverBot({
    String reply = '',
    Map<String, String> answers = const <String, String>{},
    required String lang,
  }) async {
    final c = _client;
    if (c == null || isDemoMode) return null;
    return c.discoverBot(reply: reply, answers: answers, lang: lang);
  }
}
