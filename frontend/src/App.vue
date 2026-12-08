<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">智能客服意图分类训练系统</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">对客服对话进行意图标注和分类模型训练，标注员标注用户意图和槽位信息，训练模型后上线实时意图分类服务，经运营复核后持续优化模型效果。</span>
      </header>
      <RouterView :key="$route.path" />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "批注复核（有限排版）", path: "/annotation-review" }, { label: "对话源管理", path: "/conversation_source" }, { label: "意图分类", path: "/intent_taxonomy" }, { label: "槽位定义", path: "/slot_define" }, { label: "标注任务", path: "/annotation_task" }, { label: "标注审核", path: "/annotation_audit" }, { label: "训练语料", path: "/training_corpus" }, { label: "模型注册", path: "/model_registry" }, { label: "训练管道", path: "/training_pipeline" }, { label: "模型评估", path: "/model_evaluation" }, { label: "意图服务", path: "/intent_service" }, { label: "服务复核", path: "/service_review" }, { label: "反馈闭环", path: "/feedback_loop" }, { label: "意图看板", path: "/intent_dashboard" }, { label: "规则配置", path: "/rule_config" }, { label: "告警通知", path: "/alert_notify" }, { label: "数据报告", path: "/data_report" }, { label: "AB测试", path: "/model_ab_test" }, { label: "语料导出", path: "/corpus_export" }, { label: "系统设置", path: "/system_settings" }, { label: "数据清理", path: "/data_cleanup" }]
</script>
