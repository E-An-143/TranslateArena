import QtQuick

Text {
    required property real probability
    required property bool majorScope
    property string legacyPrefix: ""

    readonly property int percent: Math.round(probability * 100)
    readonly property bool lowRisk: (majorScope ? percent : probability * 100) < 15
    readonly property string statusLabel: lowRisk ? "错译迹象较弱" : "建议复核"
    readonly property string percentSuffix: "（" + percent + "%）"

    textFormat: majorScope ? Text.StyledText : Text.PlainText
    text: majorScope ? (lowRisk ? statusLabel : "<b>" + statusLabel + "</b>") + percentSuffix
                     : legacyPrefix + percent + "%"
    Accessible.name: majorScope ? statusLabel + percentSuffix : text
    color: probability >= 0.5 ? Theme.error : lowRisk ? Theme.success : Theme.secondary
    font.family: Theme.font
    font.weight: Theme.bodyWeight
}
