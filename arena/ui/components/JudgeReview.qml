import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollView {
    id: root
    property var record: ({})
    property string evaluator: "LLM"
    property int resultHorizontalMargin: 12

    readonly property bool isSystemOne: evaluator !== "LLM"
    readonly property var verdict: (isSystemOne ? (record.systemone_judges || {})[evaluator] : record.judge) || ({})
    readonly property bool hasScores: Object.keys(verdict.scores || {}).length > 0
    readonly property var mistranslationMap: verdict.mistranslation || ({})
    readonly property bool majorMistranslationScope: verdict.mistranslation_scope === "major"
    readonly property var mistranslationKeys: ["A", "B", "C"].filter(k => mistranslationMap[k] !== undefined)
    readonly property bool hasVerdict: isSystemOne
        ? verdict.status === "completed" && (!!verdict.winner || hasScores || mistranslationKeys.length > 0)
        : hasScores
    readonly property string activeStatus: {
        if (isSystemOne) return verdict.status || ""
        if (record.llm_judge_status) return record.llm_judge_status
        if (hasScores) return "completed"
        const active = Array.from(record.active_judges || [])
        if (active.length === 0 || active.includes(evaluator)) {
            if (record.stage === "judging") return "running"
            if (record.stage === "judge_error") return "error"
        }
        return ""
    }
    readonly property string activeError: (isSystemOne ? verdict.error : record.llm_judge_error) || ""
    readonly property string lastResultId: ["C", "B", "A"].find(agentId => (verdict.scores || {})[agentId] !== undefined) || ""
    readonly property real resultContentHeight: hasVerdict ? reviewContents.implicitHeight : 0
    readonly property bool narrowResults: availableWidth - 2 * resultHorizontalMargin < (mistranslationKeys.length ? 272 : 220)

    clip: true; contentWidth: availableWidth
    rightPadding: ScrollBar.vertical.width + 6
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
    background: Item {}

    readonly property int livePaneCount: (!hasVerdict && !isSystemOne && !!(record && record.judge_reasoning) ? 1 : 0)
                                         + (!hasVerdict && !isSystemOne && !!(record && record.judge_preview) ? 1 : 0)
    readonly property real livePaneHeight: Math.max(140, (availableHeight
        - (statusLabel.visible ? statusLabel.implicitHeight + 12 : 0)
        - Math.max(0, livePaneCount - 1) * 12) / Math.max(1, livePaneCount))

    ColumnLayout {
        id: reviewContents
        width: root.availableWidth
        height: root.hasVerdict ? Math.max(implicitHeight, root.availableHeight) : implicitHeight
        spacing: root.hasVerdict ? 0 : 12

        Text {
            id: statusLabel
            objectName: root.objectName + "Placeholder"
            visible: !root.hasVerdict && !!text
            text: {
                if (root.activeStatus === "running") {
                    return root.isSystemOne ? ("正在通过 SystemOne (" + root.evaluator + ") 逐路评估…") : "正在评审"
                }
                if (root.activeStatus === "error") {
                    return root.activeError || "评审失败"
                }
                if (root.activeStatus === "cancelled") {
                    return "评审已取消"
                }
                return ""
            }
            color: root.activeStatus === "error" ? Theme.error : Theme.tertiary
            font.family: Theme.font; font.weight: Theme.bodyWeight; font.pixelSize: Theme.bodySize
            Layout.fillWidth: true; wrapMode: Text.Wrap
        }

        PreviewPane {
            objectName: root.objectName + "Reasoning"
            visible: !root.hasVerdict && !root.isSystemOne && !!(root.record && root.record.judge_reasoning)
            Layout.fillWidth: true; Layout.preferredHeight: root.livePaneHeight
            contentMargin: 0; muted: true; textSize: Theme.previewSize
            color: "transparent"
            text: (root.record && root.record.judge_reasoning) || ""
            streaming: root.record && root.record.stage === "judging"
        }

        PreviewPane {
            objectName: root.objectName + "Output"
            visible: !root.hasVerdict && !root.isSystemOne && !!(root.record && root.record.judge_preview)
            Layout.fillWidth: true; Layout.preferredHeight: root.livePaneHeight
            heading: "评审输出"; textSize: Theme.judgeSize
            color: "transparent"
            text: (root.record && root.record.judge_preview) || ""
            streaming: root.record && root.record.stage === "judging"
        }

        ColumnLayout {
            id: mistranslationPanel
            objectName: root.objectName + "MistranslationPanel"
            visible: root.hasVerdict && !root.hasScores && root.isSystemOne && root.mistranslationKeys.length > 0
            Layout.fillWidth: true
            spacing: 12
            Text {
                objectName: root.objectName + "MistranslationHeading"
                visible: !root.majorMistranslationScope
                text: "错译风险"
                color: Theme.secondary; font.family: Theme.font; font.pixelSize: Theme.controlSize; font.weight: Theme.emphasisWeight
                Layout.fillWidth: true; wrapMode: Text.Wrap
                Layout.leftMargin: root.resultHorizontalMargin; Layout.rightMargin: root.resultHorizontalMargin
            }
            Repeater {
                model: root.mistranslationKeys
                Rectangle {
                    id: misRow
                    required property string modelData
                    readonly property real prob: Number(root.mistranslationMap[modelData] || 0)
                    objectName: root.objectName + "MistranslationRow" + modelData
                    Layout.fillWidth: true
                    implicitHeight: misCol.implicitHeight + 16
                    color: Theme.background
                    radius: 10
                    ColumnLayout {
                        id: misCol
                        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                        anchors.margins: 8; anchors.leftMargin: 12; anchors.rightMargin: 12
                        spacing: 6
                        GridLayout {
                            Layout.fillWidth: true; columns: root.narrowResults ? 1 : 2
                            columnSpacing: 6; rowSpacing: 2
                            RowLayout {
                                Layout.fillWidth: true; spacing: 6
                                Text {
                                    text: "Agent " + misRow.modelData
                                    color: Theme.text; font.family: Theme.font; font.weight: Theme.emphasisWeight; font.pixelSize: Theme.judgeSize
                                }
                                Icon {
                                    objectName: root.objectName + "MistranslationWinner" + misRow.modelData
                                    visible: root.verdict.winner === misRow.modelData
                                    name: "trophy"; color: Theme.accent
                                    implicitWidth: 16; implicitHeight: 16
                                    Accessible.name: root.majorMistranslationScope ? "严重翻译错误概率最低" : "错译风险最低"
                                }
                                Item { Layout.fillWidth: true }
                            }
                            MistranslationStatus {
                                id: scorelessMistranslation
                                objectName: root.objectName + "MistranslationValue" + misRow.modelData
                                probability: misRow.prob
                                majorScope: root.majorMistranslationScope
                                legacyPrefix: "错译风险 "
                                color: probability >= 0.5 ? Theme.error : lowRisk ? Theme.success : Theme.accent
                                font.weight: majorScope ? Theme.bodyWeight : Theme.emphasisWeight
                                font.pixelSize: Theme.controlSize
                                Layout.alignment: Qt.AlignRight
                            }
                        }
                        Rectangle {
                            Layout.fillWidth: true; height: 6; radius: 3; color: Theme.line
                            Rectangle {
                                width: Math.max(2, parent.width * Math.min(1, Math.max(0, misRow.prob)))
                                height: parent.height; radius: 3; color: scorelessMistranslation.color
                            }
                        }
                    }
                }
            }
            Item { Layout.fillHeight: true }
        }

        Repeater {
            model: ["A", "B", "C"]
            Rectangle {
                id: review
                required property string modelData
                readonly property var score: (root.verdict.scores || {})[modelData]
                readonly property var card: (root.verdict.candidates || {})[modelData] || ({})
                readonly property bool hasMis: root.isSystemOne && root.mistranslationMap[modelData] !== undefined
                readonly property real misProb: hasMis ? Number(root.mistranslationMap[modelData]) : 0
                objectName: root.objectName + "Candidate" + modelData
                visible: score !== undefined
                Layout.fillWidth: true; Layout.fillHeight: modelData !== root.lastResultId
                Layout.minimumHeight: implicitHeight
                implicitHeight: details.implicitHeight + (modelData !== root.lastResultId ? 12 : 0)
                color: "transparent"
                ColumnLayout {
                    id: details
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                    anchors.leftMargin: root.resultHorizontalMargin; anchors.rightMargin: root.resultHorizontalMargin
                    spacing: 4
                    GridLayout {
                        Layout.fillWidth: true; columns: 3
                        columnSpacing: 6; rowSpacing: 2
                        RowLayout {
                            Layout.row: 0; Layout.column: 0; Layout.fillWidth: true; spacing: 6
                            Text { text: "Agent " + review.modelData; color: Theme.text; font.family: Theme.font; font.weight: Theme.emphasisWeight; font.pixelSize: Theme.judgeSize }
                            Icon {
                                objectName: root.objectName + "Winner" + review.modelData
                                visible: root.hasVerdict && root.verdict.winner === review.modelData
                                name: "trophy"; color: Theme.accent
                                implicitWidth: 18; implicitHeight: 18
                                Accessible.name: "胜出译文"
                            }
                            Item { Layout.fillWidth: true }
                        }
                        MistranslationStatus {
                            objectName: root.objectName + "MistranslationBadge" + review.modelData
                            visible: review.hasMis
                            probability: review.misProb
                            majorScope: root.majorMistranslationScope
                            legacyPrefix: "错译风险 "
                            font.pixelSize: Theme.captionSize
                            Layout.row: root.narrowResults ? 1 : 0
                            Layout.column: root.narrowResults ? 0 : 1
                            Layout.columnSpan: root.narrowResults ? 3 : 1
                            Layout.alignment: Qt.AlignRight
                        }
                        Text {
                            objectName: root.objectName + "TotalScore" + review.modelData
                            visible: review.score !== undefined
                            text: review.score !== undefined ? Number(review.score).toFixed(2) : ""
                            color: root.verdict.winner === review.modelData ? Theme.accent : Theme.secondary
                            font.family: Theme.font; font.weight: Theme.emphasisWeight; font.pixelSize: Theme.judgeSize
                            Layout.row: 0; Layout.column: 2; Layout.alignment: Qt.AlignRight
                        }
                    }
                    GridLayout {
                        visible: review.card.fidelity !== undefined
                        Layout.fillWidth: true; columns: width < 360 ? 1 : 2; columnSpacing: 12; rowSpacing: 2
                        Repeater {
                            model: [{key:"fidelity",name:"忠实性"},{key:"fluency",name:"语言表达"},{key:"terminology",name:"术语一致性"},{key:"style",name:"文体适配"}]
                            RowLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: 8
                                Text { objectName: root.objectName + "DimensionLabel" + review.modelData + modelData.key; text: modelData.name; color: Theme.secondary; font.family: Theme.font; font.weight: Theme.bodyWeight; font.pixelSize: Theme.judgeSize; Layout.fillWidth: true }
                                Text { objectName: root.objectName + "DimensionScore" + review.modelData + modelData.key; text: modelData.key === "terminology" && review.card[modelData.key] == null ? "不适用" : review.card[modelData.key] !== undefined ? Number(review.card[modelData.key]).toFixed(1) : ""; color: Theme.text; font.family: Theme.font; font.weight: Theme.emphasisWeight; font.pixelSize: Theme.judgeSize }
                            }
                        }
                    }
                }
            }
        }
    }
}
