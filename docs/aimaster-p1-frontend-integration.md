# AI Master P1 前端集成设计

## 概述

P1 前端集成主要包含两个功能：
1. 需求详情页显示证据链
2. 需求详情页显示复核问题列表

## 1. 需求详情页 - 证据链展示

### API 端点

**GET `/api/requirements/<requirement_id>/evidences/`**

```python
# backend/apps/requirements_mgmt/views.py

@api_view(["GET"])
def get_requirement_evidences(request, requirement_id):
    """获取需求的证据链列表。"""
    requirement = get_object_or_404(Requirement, id=requirement_id)
    version = requirement.versions.filter(version_no=requirement.current_version).first()
    
    if not version:
        return Response({"evidences": []})
    
    evidences = RequirementEvidence.objects.filter(requirement_version=version)
    
    data = [{
        "id": e.id,
        "file_path": e.file_path,
        "line_number": e.line_number,
        "snippet": e.snippet,
        "confidence": e.confidence,
        "created_at": e.created_at.isoformat(),
    } for e in evidences]
    
    return Response({"evidences": data})
```

### 前端组件

**`frontend/src/components/RequirementEvidenceList.vue`**

```vue
<template>
  <div class="requirement-evidence-list">
    <el-card>
      <template #header>
        <div class="card-header">
          <span>证据链</span>
          <el-tag v-if="evidences.length === 0" type="warning" size="small">
            缺少证据
          </el-tag>
          <el-tag v-else type="success" size="small">
            {{ evidences.length }} 条证据
          </el-tag>
        </div>
      </template>

      <el-empty v-if="evidences.length === 0" description="暂无证据链" />

      <el-timeline v-else>
        <el-timeline-item
          v-for="evidence in evidences"
          :key="evidence.id"
          :timestamp="evidence.created_at"
          placement="top"
        >
          <el-card>
            <div class="evidence-header">
              <el-tag :type="getConfidenceType(evidence.confidence)" size="small">
                {{ getConfidenceLabel(evidence.confidence) }}
              </el-tag>
              <code class="evidence-location">
                {{ evidence.file_path }}
                <span v-if="evidence.line_number">:{{ evidence.line_number }}</span>
              </code>
              <el-button
                type="primary"
                size="small"
                link
                @click="openInEditor(evidence)"
              >
                <el-icon><Document /></el-icon>
                查看源码
              </el-button>
            </div>

            <pre v-if="evidence.snippet" class="evidence-snippet">{{ evidence.snippet }}</pre>
          </el-card>
        </el-timeline-item>
      </el-timeline>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { Document } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'

interface Evidence {
  id: number
  file_path: string
  line_number: number | null
  snippet: string
  confidence: 'high' | 'medium' | 'low'
  created_at: string
}

const props = defineProps<{
  requirementId: number
}>()

const evidences = ref<Evidence[]>([])

const getConfidenceType = (confidence: string) => {
  const map = {
    high: 'success',
    medium: 'warning',
    low: 'danger',
  }
  return map[confidence as keyof typeof map] || 'info'
}

const getConfidenceLabel = (confidence: string) => {
  const map = {
    high: '高置信度',
    medium: '中置信度',
    low: '低置信度',
  }
  return map[confidence as keyof typeof map] || confidence
}

const openInEditor = (evidence: Evidence) => {
  const url = evidence.line_number
    ? `vscode://file/${evidence.file_path}:${evidence.line_number}`
    : `vscode://file/${evidence.file_path}`
  
  window.open(url, '_blank')
  ElMessage.success('已在编辑器中打开')
}

const fetchEvidences = async () => {
  try {
    const response = await fetch(`/api/requirements/${props.requirementId}/evidences/`)
    const data = await response.json()
    evidences.value = data.evidences
  } catch (error) {
    console.error('Failed to fetch evidences:', error)
    ElMessage.error('获取证据链失败')
  }
}

onMounted(() => {
  fetchEvidences()
})
</script>

<style scoped>
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.evidence-header {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}

.evidence-location {
  flex: 1;
  font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', 'Consolas', monospace;
  font-size: 13px;
  background: #f5f7fa;
  padding: 4px 8px;
  border-radius: 4px;
}

.evidence-snippet {
  font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', 'Consolas', monospace;
  font-size: 13px;
  background: #282c34;
  color: #abb2bf;
  padding: 12px;
  border-radius: 4px;
  overflow-x: auto;
}
</style>
```

## 2. 需求详情页 - 复核问题列表

### API 端点

**GET `/api/requirements/<requirement_id>/review-issues/`**

```python
# backend/apps/requirements_mgmt/views.py

@api_view(["GET"])
def get_requirement_review_issues(request, requirement_id):
    """获取需求的复核问题列表。"""
    requirement = get_object_or_404(Requirement, id=requirement_id)
    
    issues = RequirementReviewIssue.objects.filter(
        requirement=requirement
    ).order_by("-created_at")
    
    data = [{
        "id": i.id,
        "category": i.category,
        "category_display": i.get_category_display(),
        "description": i.description,
        "code_location": i.code_location,
        "fix_suggestion": i.fix_suggestion,
        "status": i.status,
        "status_display": i.get_status_display(),
        "created_at": i.created_at.isoformat(),
        "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
    } for i in issues]
    
    return Response({"issues": data})


@api_view(["PATCH"])
def update_review_issue(request, issue_id):
    """更新复核问题状态。"""
    issue = get_object_or_404(RequirementReviewIssue, id=issue_id)
    
    status = request.data.get("status")
    if status and status in ["open", "resolved", "wontfix"]:
        issue.status = status
        if status == "resolved":
            issue.resolved_at = timezone.now()
            issue.resolved_by = request.user
        issue.save()
        
        return Response({"ok": True, "status": issue.status})
    
    return Response({"ok": False, "error": "Invalid status"}, status=400)
```

### 前端组件

**`frontend/src/components/RequirementReviewIssues.vue`**

```vue
<template>
  <div class="requirement-review-issues">
    <el-card>
      <template #header>
        <div class="card-header">
          <span>复核问题</span>
          <el-badge
            :value="openIssuesCount"
            :type="openIssuesCount > 0 ? 'danger' : 'success'"
            class="item"
          >
            <el-button @click="fetchIssues" size="small">刷新</el-button>
          </el-badge>
        </div>
      </template>

      <el-empty v-if="issues.length === 0" description="暂无复核问题" />

      <el-collapse v-else v-model="activeNames">
        <el-collapse-item
          v-for="issue in issues"
          :key="issue.id"
          :name="issue.id"
        >
          <template #title>
            <div class="issue-title">
              <el-tag :type="getCategoryType(issue.category)" size="small">
                {{ issue.category_display }}
              </el-tag>
              <el-tag :type="getStatusType(issue.status)" size="small">
                {{ issue.status_display }}
              </el-tag>
              <span class="issue-desc">{{ issue.description }}</span>
            </div>
          </template>

          <div class="issue-content">
            <el-descriptions :column="1" border>
              <el-descriptions-item label="问题描述">
                {{ issue.description }}
              </el-descriptions-item>
              
              <el-descriptions-item v-if="issue.code_location" label="代码位置">
                <code>{{ issue.code_location }}</code>
                <el-button
                  type="primary"
                  size="small"
                  link
                  @click="openCodeLocation(issue.code_location)"
                >
                  查看
                </el-button>
              </el-descriptions-item>
              
              <el-descriptions-item v-if="issue.fix_suggestion" label="修复建议">
                <el-alert
                  :title="issue.fix_suggestion"
                  type="info"
                  :closable="false"
                />
              </el-descriptions-item>
              
              <el-descriptions-item label="创建时间">
                {{ formatDate(issue.created_at) }}
              </el-descriptions-item>
              
              <el-descriptions-item v-if="issue.resolved_at" label="解决时间">
                {{ formatDate(issue.resolved_at) }}
              </el-descriptions-item>
            </el-descriptions>

            <div class="issue-actions">
              <el-button
                v-if="issue.status === 'open'"
                type="success"
                size="small"
                @click="resolveIssue(issue)"
              >
                标记为已解决
              </el-button>
              <el-button
                v-if="issue.status === 'open'"
                type="info"
                size="small"
                @click="wontfixIssue(issue)"
              >
                标记为不修复
              </el-button>
              <el-button
                v-if="issue.status !== 'open'"
                type="warning"
                size="small"
                @click="reopenIssue(issue)"
              >
                重新打开
              </el-button>
            </div>
          </div>
        </el-collapse-item>
      </el-collapse>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { formatDate } from '@/utils/date'

interface ReviewIssue {
  id: number
  category: string
  category_display: string
  description: string
  code_location: string
  fix_suggestion: string
  status: 'open' | 'resolved' | 'wontfix'
  status_display: string
  created_at: string
  resolved_at: string | null
}

const props = defineProps<{
  requirementId: number
}>()

const issues = ref<ReviewIssue[]>([])
const activeNames = ref<number[]>([])

const openIssuesCount = computed(() => {
  return issues.value.filter(i => i.status === 'open').length
})

const getCategoryType = (category: string) => {
  const map: Record<string, string> = {
    omission: 'warning',
    contradiction: 'danger',
    misclassification: 'warning',
    ui_description: 'info',
    scenario_gap: 'warning',
    no_evidence: 'danger',
    untestable: 'danger',
  }
  return map[category] || 'info'
}

const getStatusType = (status: string) => {
  const map: Record<string, string> = {
    open: 'danger',
    resolved: 'success',
    wontfix: 'info',
  }
  return map[status] || 'info'
}

const openCodeLocation = (location: string) => {
  const [filePath, lineNumber] = location.split(':')
  const url = lineNumber
    ? `vscode://file/${filePath}:${lineNumber}`
    : `vscode://file/${filePath}`
  window.open(url, '_blank')
}

const fetchIssues = async () => {
  try {
    const response = await fetch(`/api/requirements/${props.requirementId}/review-issues/`)
    const data = await response.json()
    issues.value = data.issues
  } catch (error) {
    console.error('Failed to fetch review issues:', error)
    ElMessage.error('获取复核问题失败')
  }
}

const updateIssueStatus = async (issue: ReviewIssue, status: string) => {
  try {
    const response = await fetch(`/api/requirements/review-issues/${issue.id}/`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    })
    
    if (response.ok) {
      ElMessage.success('状态更新成功')
      await fetchIssues()
    } else {
      ElMessage.error('状态更新失败')
    }
  } catch (error) {
    console.error('Failed to update issue status:', error)
    ElMessage.error('状态更新失败')
  }
}

const resolveIssue = (issue: ReviewIssue) => {
  updateIssueStatus(issue, 'resolved')
}

const wontfixIssue = (issue: ReviewIssue) => {
  updateIssueStatus(issue, 'wontfix')
}

const reopenIssue = (issue: ReviewIssue) => {
  updateIssueStatus(issue, 'open')
}

onMounted(() => {
  fetchIssues()
})
</script>

<style scoped>
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.issue-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
}

.issue-desc {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.issue-content {
  padding: 12px 0;
}

.issue-actions {
  margin-top: 16px;
  display: flex;
  gap: 8px;
}
</style>
```

## 3. 集成到需求详情页

**`frontend/src/views/RequirementDetail.vue`** (修改)

```vue
<template>
  <div class="requirement-detail">
    <!-- 现有的需求详情内容 -->
    
    <!-- 新增：证据链区域 -->
    <RequirementEvidenceList :requirement-id="requirementId" />
    
    <!-- 新增：复核问题区域 -->
    <RequirementReviewIssues :requirement-id="requirementId" />
  </div>
</template>

<script setup lang="ts">
import { useRoute } from 'vue-router'
import RequirementEvidenceList from '@/components/RequirementEvidenceList.vue'
import RequirementReviewIssues from '@/components/RequirementReviewIssues.vue'

const route = useRoute()
const requirementId = Number(route.params.id)
</script>
```

## 4. URL 配置

**`backend/apps/requirements_mgmt/urls.py`** (新增)

```python
from django.urls import path
from . import views

urlpatterns = [
    # 现有路由...
    
    # 证据链
    path(
        "requirements/<int:requirement_id>/evidences/",
        views.get_requirement_evidences,
        name="requirement-evidences",
    ),
    
    # 复核问题
    path(
        "requirements/<int:requirement_id>/review-issues/",
        views.get_requirement_review_issues,
        name="requirement-review-issues",
    ),
    path(
        "requirements/review-issues/<int:issue_id>/",
        views.update_review_issue,
        name="update-review-issue",
    ),
]
```

## 5. 实施步骤

1. **后端API** (30分钟)
   - 在 `backend/apps/requirements_mgmt/views.py` 添加3个API端点
   - 在 `backend/apps/requirements_mgmt/urls.py` 添加路由配置

2. **前端组件** (1小时)
   - 创建 `RequirementEvidenceList.vue` 组件
   - 创建 `RequirementReviewIssues.vue` 组件
   - 更新 `RequirementDetail.vue` 集成两个新组件

3. **测试验证** (30分钟)
   - 创建测试需求并添加证据链
   - 运行 `review_requirement_spec` 生成复核问题
   - 验证前端展示和交互

## 6. 功能截图设计

### 证据链展示
```
┌─────────────────────────────────────────────────┐
│ 证据链                              [3 条证据]  │
├─────────────────────────────────────────────────┤
│ ○ [高置信度] backend/apps/music/services.py:45 │
│   │                                 [查看源码]   │
│   └─ def parse_share_link(url):                 │
│      │   """解析分享链接"""                     │
│                                                  │
│ ○ [中置信度] backend/apps/music/models.py:12   │
│   │                                 [查看源码]   │
│   └─ class Track(models.Model):                 │
│      │   title = models.CharField(...)          │
└─────────────────────────────────────────────────┘
```

### 复核问题列表
```
┌─────────────────────────────────────────────────┐
│ 复核问题                        [2个待处理] 刷新 │
├─────────────────────────────────────────────────┤
│ ▶ [场景缺口] [待处理] 需求只描述正常场景...     │
│ ▶ [UI描述] [待处理] 需求内容侧重UI描述...       │
│ ▼ [无证据] [已解决] 证据文件不存在...           │
│   ├─ 问题描述: 证据文件不存在: backend/...     │
│   ├─ 修复建议: 更新证据链为有效的文件路径       │
│   ├─ 解决时间: 2026-12-03 14:30                │
│   └─ [重新打开]                                 │
└─────────────────────────────────────────────────┘
```

## 总结

前端集成设计提供了完整的用户界面，让需求管理人员可以：

1. **查看证据链**：一目了然地看到每条需求的代码依据
2. **追溯源码**：一键跳转到编辑器查看具体代码
3. **处理复核问题**：查看AI检测到的问题并标记处理状态
4. **提升需求质量**：通过可视化的证据链和问题列表持续改进需求文档
