import { useState } from 'react';
import { KeyboardAvoidingView, ScrollView, StyleSheet, View } from 'react-native';

import { formatDate, formatInr, indianDate } from '@/lib/format';
import { emptyLine, estimateTotal, GST_RATES, validate, type FormFields, type LineFields } from '@/lib/invoice-form';

import { Button, Card, Chip, Field, Notice, Txt } from './ui';

interface Props {
  initial: FormFields;
  issueDate?: string;
  submitLabel: string;
  busy: boolean;
  error?: string;
  onSubmit: (form: FormFields) => void;
}

export function InvoiceForm({ initial, issueDate, submitLabel, busy, error, onSubmit }: Props) {
  const [form, setForm] = useState(initial);
  const [submitted, setSubmitted] = useState(false);
  const errors = submitted ? validate(form, issueDate) : {};

  const set = (change: Partial<FormFields>) => setForm((current) => ({ ...current, ...change }));
  const setLine = (index: number, change: Partial<LineFields>) =>
    set({ lines: form.lines.map((line, i) => (i === index ? { ...line, ...change } : line)) });

  const submit = () => {
    setSubmitted(true);
    if (Object.keys(validate(form, issueDate)).length === 0) onSubmit(form);
  };

  return (
    <KeyboardAvoidingView behavior="padding" style={styles.fill}>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <Field
          label="Client name"
          value={form.clientName}
          onChangeText={(clientName) => set({ clientName })}
          error={errors.clientName}
          maxLength={120}
        />
        <Field
          label="Client email (optional)"
          value={form.clientEmail}
          onChangeText={(clientEmail) => set({ clientEmail })}
          error={errors.clientEmail}
          keyboardType="email-address"
          autoCapitalize="none"
          autoCorrect={false}
        />

        {form.lines.map((line, index) => (
          <Card key={index}>
            <Txt accessibilityRole="header" style={styles.heading}>{`Item ${index + 1}`}</Txt>
            <Field
              label={`Item ${index + 1} description`}
              value={line.description}
              onChangeText={(description) => setLine(index, { description })}
              error={errors[`lines.${index}.description`]}
              maxLength={300}
            />
            <View style={styles.columns}>
              <View style={styles.fill}>
                <Field
                  label={`Item ${index + 1} quantity`}
                  value={line.quantity}
                  onChangeText={(quantity) => setLine(index, { quantity })}
                  error={errors[`lines.${index}.quantity`]}
                  keyboardType="decimal-pad"
                />
              </View>
              <View style={styles.fill}>
                <Field
                  label={`Item ${index + 1} price (₹)`}
                  value={line.price}
                  onChangeText={(price) => setLine(index, { price })}
                  error={errors[`lines.${index}.price`]}
                  keyboardType="decimal-pad"
                />
              </View>
            </View>
            {form.lines.length > 1 ? (
              <Button
                kind="danger"
                title="Remove item"
                accessibilityLabel={`Remove item ${index + 1}`}
                onPress={() => set({ lines: form.lines.filter((_, i) => i !== index) })}
              />
            ) : null}
          </Card>
        ))}
        {form.lines.length < 50 ? (
          <Button kind="secondary" title="Add item" onPress={() => set({ lines: [...form.lines, emptyLine] })} />
        ) : null}

        <Txt muted>GST</Txt>
        <View style={styles.chips}>
          {GST_RATES.map((rate) => (
            <Chip key={rate} label={`${rate}%`} selected={form.gstRate === rate} onPress={() => set({ gstRate: rate })} />
          ))}
        </View>

        <Field
          label="Due date (YYYY-MM-DD)"
          value={form.dueDate}
          onChangeText={(dueDate) => set({ dueDate })}
          error={errors.dueDate}
          keyboardType="numbers-and-punctuation"
          maxLength={10}
        />
        <View style={styles.chips}>
          {[7, 15, 30].map((days) => {
            const date = indianDate(days);
            return (
              <Chip
                key={days}
                label={`${days} days (${formatDate(date)})`}
                selected={form.dueDate === date}
                onPress={() => set({ dueDate: date })}
              />
            );
          })}
        </View>
        <Field
          label="Notes (optional)"
          value={form.notes}
          onChangeText={(notes) => set({ notes })}
          multiline
          maxLength={2000}
        />

        <Txt style={styles.total}>{`Total ${formatInr(estimateTotal(form))}`}</Txt>
        {error ? <Notice tone="danger">{error}</Notice> : null}
        {Object.keys(errors).length ? <Notice tone="danger">Fix the fields marked in red.</Notice> : null}
        <Button title={submitLabel} onPress={submit} busy={busy} />
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  content: { padding: 16, gap: 14, paddingBottom: 48 },
  heading: { fontWeight: '700' },
  columns: { flexDirection: 'row', gap: 12 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  total: { fontSize: 20, fontWeight: '700', textAlign: 'right' },
});
