/**
 * The services HubBot can be connected to with a few taps.
 *
 * To add one, add an entry: its address, and which rights to ask for when the
 * owner lets HubBot only read, or also change things. Anything not listed here
 * can still be connected by its address.
 *
 * Licensed under AGPL-3.0 (see LICENSE).
 */

export interface ServicePart {
  key: string;
  label: { ko: string; en: string };
  url: string;
  /** The rights to ask for. `offered` is what the service says it has. */
  rights: (changes: boolean, offered: string[]) => string[];
  /** A harmless read that shows that the connection really works. */
  check?: { tool: string; args: Record<string, unknown> };
  /** Tools that are never offered. */
  without?: string[];
}

export interface Service {
  id: string;
  name: string;
  about: { ko: string; en: string };
  parts: ServicePart[];
  /** The service registers nobody by itself: the owner makes a client there first. */
  ownClient?: { page: string; idPattern: RegExp };
  /** Extra words the service's sign-in page needs. */
  ask?: Record<string, string>;
  /** One sign-in for several servers cannot name a single one of them. */
  manyServers?: boolean;
  /** The sign-in makes no difference between reading and changing. */
  oneRight?: boolean;
}

const google = (name: string) => `https://www.googleapis.com/auth/${name}`;
const exactly = (read: string[], change: string[]) => (changes: boolean) => (changes ? change : read).map(google);
const only = (read: RegExp, change: RegExp) => (changes: boolean, offered: string[]) => offered.filter((right) => (changes ? change : read).test(right));

export const SERVICES: readonly Service[] = [
  {
    id: "google",
    name: "Google",
    about: {
      ko: "Gmail, 캘린더, 드라이브, 할 일을 한 번에 연결합니다.",
      en: "Connects Gmail, Calendar, Drive and Tasks at once.",
    },
    // `/v1self` is Google's address for clients that cannot show Google's own
    // approval window. It leaves out what always needs one, like sending mail.
    parts: [
      {
        key: "gmail",
        label: { ko: "Gmail", en: "Gmail" },
        url: "https://gmailmcp.googleapis.com/mcp/v1self",
        rights: exactly(["gmail.readonly"], ["gmail.modify"]),
        check: { tool: "list_labels", args: {} },
        // A filter keeps acting on mail long after the card was answered.
        without: ["create_filter"],
      },
      {
        key: "calendar",
        label: { ko: "캘린더", en: "Calendar" },
        url: "https://calendarmcp.googleapis.com/mcp/v1self",
        rights: exactly(
          ["calendar.calendarlist.readonly", "calendar.events.freebusy", "calendar.events.readonly"],
          ["calendar.calendarlist.readonly", "calendar.events.freebusy", "calendar.events"],
        ),
        check: { tool: "list_calendars", args: { pageSize: 1 } },
      },
      {
        key: "drive",
        label: { ko: "드라이브", en: "Drive" },
        url: "https://drivemcp.googleapis.com/mcp/v1self",
        rights: exactly(["drive.readonly"], ["drive.readonly", "drive.file"]),
        check: { tool: "list_recent_files", args: { pageSize: 1 } },
        // Base64 of a whole file helps nobody in a chat; read_file_content does.
        without: ["download_file_content"],
      },
      {
        key: "tasks",
        label: { ko: "할 일", en: "Tasks" },
        url: "https://tasksmcp.googleapis.com/mcp/v1self",
        rights: exactly(["tasks.readonly"], ["tasks"]),
        check: { tool: "list_task_lists", args: { pageSize: 1 } },
      },
    ],
    ownClient: {
      page: "https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=web&isAgent=true",
      idPattern: /^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$/,
    },
    ask: { access_type: "offline", prompt: "consent" },
    manyServers: true,
  },
  {
    id: "notion",
    name: "Notion",
    about: { ko: "페이지와 데이터베이스를 찾고 읽습니다.", en: "Finds and reads pages and databases." },
    parts: [{ key: "notion", label: { ko: "Notion", en: "Notion" }, url: "https://mcp.notion.com/mcp", rights: () => [] }],
    oneRight: true,
  },
  {
    id: "linear",
    name: "Linear",
    about: { ko: "이슈와 프로젝트를 봅니다.", en: "Looks at issues and projects." },
    parts: [{ key: "linear", label: { ko: "Linear", en: "Linear" }, url: "https://mcp.linear.app/mcp", rights: only(/^read$/, /^(read|write)$/) }],
  },
  {
    id: "atlassian",
    name: "Jira · Confluence",
    about: { ko: "Jira 이슈와 Confluence 문서를 봅니다.", en: "Looks at Jira issues and Confluence pages." },
    parts: [{
      key: "atlassian",
      label: { ko: "Jira · Confluence", en: "Jira · Confluence" },
      url: "https://mcp.atlassian.com/v2/mcp",
      rights: only(
        /^(offline_access|read:me|read:account|(read|search):(jira|confluence):.+)$/,
        /^(offline_access|read:me|read:account|(read|search|write):(jira|confluence):.+)$/,
      ),
    }],
  },
  {
    id: "canva",
    name: "Canva",
    about: { ko: "디자인과 폴더를 찾아봅니다.", en: "Finds designs and folders." },
    parts: [{ key: "canva", label: { ko: "Canva", en: "Canva" }, url: "https://mcp.canva.com/mcp", rights: only(/:read$/, /:(read|write)$/) }],
  },
];

export const serviceById = (id: string): Service | null => SERVICES.find((service) => service.id === id) ?? null;
