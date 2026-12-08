pragma Singleton
import QtQuick
QtObject {
    readonly property color background: "#f5f5f7"
    readonly property color sidebar: "#ededf0"
    readonly property color card: "#ffffff"
    readonly property color raised: "#fafafb"
    readonly property color text: "#1d1d1f"
    readonly property color secondary: "#777780"
    readonly property color tertiary: "#a0a0a8"
    readonly property color line: "#e7e7eb"
    readonly property color hover: "#e5e5ea"
    readonly property color accent: "#3478f6"
    readonly property color accentSoft: "#edf3ff"
    readonly property color success: "#398566"
    readonly property color error: "#b65550"
    readonly property color overlay: "#65000000"
    readonly property string font: "MiSans"
    // Use the bundled typeface's original Regular / Medium weight values.
    readonly property int bodyWeight: 330
    readonly property int emphasisWeight: 380
    // Logical pixel sizes; each text role has one explicit size across the UI.
    readonly property int tinySize: 12
    readonly property int captionSize: 13
    readonly property int controlSize: 14
    readonly property int bodySize: 15
    readonly property int cardTitleSize: 16
    readonly property int sectionTitleSize: 18
    readonly property int scoreSize: 19
    readonly property int dialogTitleSize: 24
    readonly property int pageTitleSize: 30
    readonly property int previewSize: bodySize
    readonly property int sourceSize: 17
    readonly property int judgeSize: 17
    readonly property int readingSize: 17
    readonly property real readingLineHeight: 1.3
    readonly property int radius: 16
    function identity(i) { return ["#738ca7", "#829480", "#a58b79"][i] }
}
