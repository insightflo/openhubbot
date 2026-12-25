#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
#[repr(u8)]
pub enum ActionRiskLevel {
    ReadOnly = 0,
    LowWrite = 1,
    Destructive = 2,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum ApprovalPolicyLimit {
    ReadOnlyOnly,
    AllowLowWrite,
    AllowAll,
}

impl ApprovalPolicyLimit {
    const fn max_level(self) -> ActionRiskLevel {
        match self {
            Self::ReadOnlyOnly => ActionRiskLevel::ReadOnly,
            Self::AllowLowWrite => ActionRiskLevel::LowWrite,
            Self::AllowAll => ActionRiskLevel::Destructive,
        }
    }
}

pub const fn level_within(level: ActionRiskLevel, limit: ApprovalPolicyLimit) -> bool {
    (level as u8) <= (limit.max_level() as u8)
}

pub const fn needs_human_approval(level: ActionRiskLevel, limit: ApprovalPolicyLimit) -> bool {
    !level_within(level, limit)
}

pub fn classify_tool_risk(tool_name: &str) -> ActionRiskLevel {
    if is_read_only_tool(tool_name) {
        ActionRiskLevel::ReadOnly
    } else if is_low_write_tool(tool_name) {
        ActionRiskLevel::LowWrite
    } else {
        ActionRiskLevel::Destructive
    }
}

fn is_read_only_tool(tool_name: &str) -> bool {
    tool_name.starts_with("list_")
        || tool_name.starts_with("get_")
        || tool_name.starts_with("read_")
        || tool_name.starts_with("search_")
        || tool_name.starts_with("diagnose_")
        || tool_name == "executive_briefing"
}

fn is_low_write_tool(tool_name: &str) -> bool {
    matches!(
        tool_name,
        "upsert_bot_schedule" | "create_and_assign_task" | "update_task" | "notify_user_progress"
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn risk_levels_have_stable_order_and_values() {
        assert_eq!(ActionRiskLevel::ReadOnly as u8, 0);
        assert_eq!(ActionRiskLevel::LowWrite as u8, 1);
        assert_eq!(ActionRiskLevel::Destructive as u8, 2);
        assert!(ActionRiskLevel::ReadOnly < ActionRiskLevel::LowWrite);
        assert!(ActionRiskLevel::LowWrite < ActionRiskLevel::Destructive);
    }

    #[test]
    fn level_within_covers_every_level_and_limit() {
        let cases = [
            (
                ActionRiskLevel::ReadOnly,
                ApprovalPolicyLimit::ReadOnlyOnly,
                true,
            ),
            (
                ActionRiskLevel::LowWrite,
                ApprovalPolicyLimit::ReadOnlyOnly,
                false,
            ),
            (
                ActionRiskLevel::Destructive,
                ApprovalPolicyLimit::ReadOnlyOnly,
                false,
            ),
            (
                ActionRiskLevel::ReadOnly,
                ApprovalPolicyLimit::AllowLowWrite,
                true,
            ),
            (
                ActionRiskLevel::LowWrite,
                ApprovalPolicyLimit::AllowLowWrite,
                true,
            ),
            (
                ActionRiskLevel::Destructive,
                ApprovalPolicyLimit::AllowLowWrite,
                false,
            ),
            (
                ActionRiskLevel::ReadOnly,
                ApprovalPolicyLimit::AllowAll,
                true,
            ),
            (
                ActionRiskLevel::LowWrite,
                ApprovalPolicyLimit::AllowAll,
                true,
            ),
            (
                ActionRiskLevel::Destructive,
                ApprovalPolicyLimit::AllowAll,
                true,
            ),
        ];

        for (level, limit, expected) in cases {
            assert_eq!(level_within(level, limit), expected, "{level:?} {limit:?}");
        }
    }

    #[test]
    fn needs_human_approval_is_the_policy_boundary_complement() {
        for level in [
            ActionRiskLevel::ReadOnly,
            ActionRiskLevel::LowWrite,
            ActionRiskLevel::Destructive,
        ] {
            for limit in [
                ApprovalPolicyLimit::ReadOnlyOnly,
                ApprovalPolicyLimit::AllowLowWrite,
                ApprovalPolicyLimit::AllowAll,
            ] {
                assert_eq!(
                    needs_human_approval(level, limit),
                    !level_within(level, limit)
                );
            }
        }
    }

    #[test]
    fn read_only_prefixes_are_read_only() {
        for tool_name in [
            "list_peers",
            "list_bot_schedules",
            "get_room",
            "read_room_messages",
            "search_messages",
            "diagnose_stuck_task",
        ] {
            assert_eq!(classify_tool_risk(tool_name), ActionRiskLevel::ReadOnly);
        }
    }

    #[test]
    fn approved_low_write_tools_are_low_write() {
        for tool_name in [
            "upsert_bot_schedule",
            "create_and_assign_task",
            "update_task",
            "notify_user_progress",
        ] {
            assert_eq!(classify_tool_risk(tool_name), ActionRiskLevel::LowWrite);
        }
    }

    #[test]
    fn destructive_prefixes_are_destructive() {
        for tool_name in [
            "delete_room",
            "delete_bot_schedule",
            "cancel_mission",
            "cancel_background_job",
            "archive_room",
        ] {
            assert_eq!(classify_tool_risk(tool_name), ActionRiskLevel::Destructive);
        }
    }

    #[test]
    fn shell_external_mutation_and_unknown_tools_fail_closed() {
        for tool_name in [
            "shell",
            "run_shell_command",
            "shell_exec",
            "external-mutation",
            "external_mutation",
            "broadcast_message",
            "update_hub_settings",
            "",
            "unknown_tool",
        ] {
            assert_eq!(classify_tool_risk(tool_name), ActionRiskLevel::Destructive);
        }
    }

    #[test]
    fn destructive_prefix_wins_over_later_read_like_text() {
        assert_eq!(
            classify_tool_risk("delete_read_cache"),
            ActionRiskLevel::Destructive
        );
        assert_eq!(
            classify_tool_risk("cancel_search_job"),
            ActionRiskLevel::Destructive
        );
    }
}
