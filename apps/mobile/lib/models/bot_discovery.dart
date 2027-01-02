/// What the hub answers at `/api/bot-discovery`: the text to send to a bot,
/// and the one way to connect it that its reply points to.
///
/// The phone has no rules of its own for which bot is which.
enum BotDiscoveryState { ask, secret, unreadable, question, guide, unknown }

/// How the person finishes connecting the bot.
enum BotGuideAction { connectInApp, runCommand, register, enterApiKey }

class BotDiscoveryOption {
  const BotDiscoveryOption({required this.value, required this.label});

  final String value;
  final String label;

  static List<BotDiscoveryOption> parseAll(Object? raw) => [
    for (final item in _maps(raw))
      if (_text(item['label']).isNotEmpty)
        BotDiscoveryOption(
          value: _text(item['value']),
          label: _text(item['label']),
        ),
  ];
}

class BotDiscoveryQuestion {
  const BotDiscoveryQuestion({
    required this.key,
    required this.title,
    required this.why,
    required this.options,
  });

  final String key;
  final String title;
  final String why;
  final List<BotDiscoveryOption> options;

  static List<BotDiscoveryQuestion> parseAll(Object? raw) => [
    for (final item in _maps(raw))
      if (_text(item['key']).isNotEmpty)
        BotDiscoveryQuestion(
          key: _text(item['key']),
          title: _text(item['title']),
          why: _text(item['why']),
          options: BotDiscoveryOption.parseAll(item['options']),
        ),
  ];
}

class BotGuideStep {
  const BotGuideStep({
    required this.title,
    required this.code,
    required this.note,
  });

  final String title;
  final String code;
  final String note;
}

class BotGuide {
  const BotGuide({
    required this.headline,
    required this.reason,
    required this.alias,
    required this.action,
    required this.command,
    required this.usesHubToken,
    required this.role,
    required this.steps,
    required this.actionStep,
    required this.limits,
  });

  final String headline;
  final String reason;

  /// A name no other bot on the hub has.
  final String alias;
  final BotGuideAction action;

  /// `openbot`, `hermes` or `cli` for [BotGuideAction.runCommand].
  final String command;

  /// The command holds the token that controls the whole hub. Otherwise it
  /// holds a code for one bot that works once.
  final bool usesHubToken;

  /// The role to register with for [BotGuideAction.register].
  final String role;
  final List<BotGuideStep> steps;

  /// The step that is done here, with a button: registering, or copying the
  /// command. `-1` when every step happens in the other app.
  final int actionStep;
  final List<String> limits;

  /// `null` when this app does not know how to finish the guide.
  static BotGuide? tryParse(Object? raw) {
    if (raw is! Map) return null;
    final action = switch (_text(raw['action'])) {
      'connect_in_app' => BotGuideAction.connectInApp,
      'run_command' => BotGuideAction.runCommand,
      'register' => BotGuideAction.register,
      'enter_api_key' => BotGuideAction.enterApiKey,
      _ => null,
    };
    if (action == null) return null;
    final register = raw['register'];
    final role = register is Map ? _text(register['role']) : '';
    if (action == BotGuideAction.register && role.isEmpty) return null;
    final steps = [
      for (final step in _maps(raw['steps']))
        BotGuideStep(
          title: _text(step['title']),
          code: _text(step['code']),
          note: _text(step['note']),
        ),
    ];
    final at = raw['action_step'];
    final actionStep = at is int && at >= 0 && at < steps.length ? at : -1;
    final here =
        action == BotGuideAction.register || action == BotGuideAction.runCommand;
    if (here && actionStep < 0) return null;
    final limits = raw['limits'];
    return BotGuide(
      headline: _text(raw['headline']),
      reason: _text(raw['reason']),
      alias: _text(raw['alias']),
      action: action,
      command: _text(raw['command']),
      usesHubToken: _text(raw['credential']) != 'one_time_code',
      role: role,
      steps: steps,
      actionStep: actionStep,
      limits: [
        if (limits is List)
          for (final limit in limits) _text(limit),
      ],
    );
  }
}

class BotDiscovery {
  const BotDiscovery({
    required this.state,
    required this.message,
    required this.firstText,
    required this.products,
    required this.questions,
    required this.guide,
  });

  final BotDiscoveryState state;
  final String message;
  final String firstText;
  final List<BotDiscoveryOption> products;
  final List<BotDiscoveryQuestion> questions;
  final BotGuide? guide;

  /// `null` for an answer this app cannot use, such as one from an older hub.
  static BotDiscovery? tryParse(Map<String, dynamic> json) {
    final name = _text(json['state']);
    final state = BotDiscoveryState.values
        .where((value) => value.name == name)
        .firstOrNull;
    if (state == null) return null;
    final guide = BotGuide.tryParse(json['guide']);
    final questions = BotDiscoveryQuestion.parseAll(json['questions']);
    if (state == BotDiscoveryState.guide && guide == null) return null;
    if (state == BotDiscoveryState.question && questions.isEmpty) return null;
    return BotDiscovery(
      state: state,
      message: _text(json['message']),
      firstText: _text(json['first_text']),
      products: BotDiscoveryOption.parseAll(json['products']),
      questions: questions,
      guide: guide,
    );
  }
}

String _text(Object? raw) => raw is String ? raw.trim() : '';

Iterable<Map<dynamic, dynamic>> _maps(Object? raw) =>
    raw is List ? raw.whereType<Map<dynamic, dynamic>>() : const [];
