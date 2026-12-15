<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div class="card budget-card">
      <label class="budget-label" for="budget-slider">
        {{ t('restocking.budgetLabel', { amount: formatCurrency(budget) }) }}
      </label>
      <!-- The slider value is always USD; only the display is converted. -->
      <input
        id="budget-slider"
        v-model.number="budget"
        data-testid="budget-slider"
        class="budget-slider"
        type="range"
        min="0"
        max="500000"
        step="5000"
      />
    </div>

    <div v-if="orderMessage" class="success-message" data-testid="order-success">{{ orderMessage }}</div>
    <div v-if="orderError" class="error" data-testid="order-error">{{ orderError }}</div>

    <div v-if="loading && !result" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else-if="result">
      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value" data-testid="stat-budget">{{ formatCurrency(result.budget) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.plannedSpend') }}</div>
          <div class="stat-value" data-testid="stat-planned">{{ formatCurrency(result.total_cost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value" data-testid="stat-remaining">{{ formatCurrency(result.remaining_budget) }}</div>
        </div>
      </div>

      <div class="card" :class="{ refreshing: loading }">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }} ({{ result.items.length }})</h3>
          <button
            class="place-order-btn"
            data-testid="place-order-btn"
            :disabled="result.items.length === 0 || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placingOrder') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="result.items.length === 0" class="empty-state" data-testid="restock-empty">
          {{ t('restocking.noItems') }}
        </div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.forecast') }}</th>
                <th class="num">{{ t('restocking.table.onHand') }}</th>
                <th class="num">{{ t('restocking.table.orderQty') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in result.items" :key="item.sku" data-testid="restock-row">
                <td>
                  <strong>{{ translateProductName(item.name) }}</strong>
                  <div class="sku">{{ item.sku }}</div>
                </td>
                <td>
                  <span :class="['badge', item.trend]">{{ trendLabel(item.trend) }}</span>
                </td>
                <td class="num">{{ item.forecasted_demand.toLocaleString() }}</td>
                <td class="num">{{ item.quantity_on_hand.toLocaleString() }}</td>
                <td class="num"><strong>{{ item.quantity.toLocaleString() }}</strong></td>
                <td class="num">{{ formatCurrencyWithDecimals(item.unit_cost) }}</td>
                <td class="num"><strong>{{ formatCurrency(item.line_total) }}</strong></td>
                <td class="num">{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency as formatCurrencyUtil, formatCurrencyWithDecimals as formatCurrencyDecUtil } from '../utils/currency'

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

    const budget = ref(100000) // USD
    const result = ref(null)
    const loading = ref(true)
    const error = ref(null)
    const submitting = ref(false)
    const orderMessage = ref('')
    const orderError = ref('')

    const formatCurrency = (v) => formatCurrencyUtil(v, currentCurrency.value)
    const formatCurrencyWithDecimals = (v) => formatCurrencyDecUtil(v, currentCurrency.value, 2)

    const trendLabel = (trend) => {
      const key = `trends.${trend}`
      const label = t(key)
      return label === key ? trend : label
    }

    const formatDate = (dateString) => {
      const d = new Date(dateString)
      if (isNaN(d.getTime())) return dateString
      return d.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
        year: 'numeric', month: 'short', day: 'numeric'
      })
    }

    // Monotonic request id: responses from superseded requests are dropped so a
    // slow earlier fetch cannot overwrite the result for the current budget.
    let requestSeq = 0

    const loadRecommendations = async () => {
      const seq = ++requestSeq
      loading.value = true
      try {
        const data = await api.getRestockRecommendations(budget.value)
        if (seq !== requestSeq) return
        result.value = data
        error.value = null
      } catch (err) {
        if (seq !== requestSeq) return
        error.value = t('restocking.loadError') + ': ' + err.message
      } finally {
        if (seq === requestSeq) loading.value = false
      }
    }

    // Debounce slider drags so we do not fire a request per step.
    let debounceTimer = null
    watch(budget, () => {
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(loadRecommendations, 250)
    })

    const placeOrder = async () => {
      if (!result.value || result.value.items.length === 0 || submitting.value) return
      submitting.value = true
      orderMessage.value = ''
      orderError.value = ''
      try {
        // Submit exactly what is displayed; cancel any pending debounced refresh
        // is unnecessary since the table reflects the last applied result.
        const items = result.value.items.map(i => ({ sku: i.sku, quantity: i.quantity }))
        const order = await api.createRestockOrder(items)
        orderMessage.value = t('restocking.orderSuccess', {
          orderNumber: order.order_number,
          days: order.lead_time_days,
          date: formatDate(order.expected_delivery)
        })
        // Stock/demand changed after ordering, so refresh recommendations.
        clearTimeout(debounceTimer)
        await loadRecommendations()
      } catch (err) {
        orderError.value = t('restocking.orderError') + ': ' + (err.response?.data?.detail || err.message)
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadRecommendations)
    onBeforeUnmount(() => {
      clearTimeout(debounceTimer)
      requestSeq++ // ignore any in-flight response after unmount
    })

    return {
      t,
      budget,
      result,
      loading,
      error,
      submitting,
      orderMessage,
      orderError,
      formatCurrency,
      formatCurrencyWithDecimals,
      trendLabel,
      translateProductName,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-card {
  padding: 1.25rem 1.5rem;
  margin-bottom: 1.5rem;
}

.budget-label {
  display: block;
  font-weight: 600;
  color: #0f172a;
  margin-bottom: 0.75rem;
}

.budget-slider {
  width: 100%;
  accent-color: #3b82f6;
}

.place-order-btn {
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.5rem 1rem;
  font-weight: 600;
  cursor: pointer;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.success-message {
  background: #d1fae5;
  color: #065f46;
  border-radius: 8px;
  padding: 0.75rem 1rem;
  margin-bottom: 1rem;
  font-weight: 500;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}

.refreshing {
  opacity: 0.6;
  transition: opacity 0.15s;
}

.sku {
  font-size: 0.75rem;
  color: #64748b;
}

th.num,
td.num {
  text-align: right;
}
</style>
