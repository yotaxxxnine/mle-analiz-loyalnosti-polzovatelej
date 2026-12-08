from src.processing import DataProcessor


def print_segment(title, table):
    """Показывает размер сегментов и долю повторных покупателей."""
    print(f'\n{title}')
    for name, row in table.iterrows():
        print(f"  {name} — {row['return_rate']:.2%} "
              f"({row['returned_users']:.0f} из {row['users_count']:.0f})")


def print_hypothesis(title, result):
    """Проверяет направление разницы долей по данным выборки."""
    conclusion = (
        'данные согласуются с гипотезой'
        if result['hypothesis_supported']
        else 'данные не подтверждают гипотезу'
    )
    print(f"{title} — {result['difference'] * 100:+.2f} п. п., {conclusion}.")


def main():
    processor = DataProcessor()
    processor.extract_data()
    processor.load_data()
    processor.load_currency_data()
    df = processor.process_data()

    # Сверяем число удалённых записей с изменением размера таблицы.
    removed = processor.initial_orders - len(df)
    if removed != (processor.duplicates_count + processor.negative_count
                   + processor.outliers_count):
        raise ValueError('Проверьте число строк после конвертации и очистки')

    processor.create_user_profiles()
    before = processor.calculate_metrics()
    processor.filter_user_profiles()
    after = processor.calculate_metrics()

    if before['total_orders'] - after['total_orders'] != processor.removed_orders:
        raise ValueError('Проверьте количество заказов исключённых профилей')

    print('\nЯНДЕКС АФИША. ПОВТОРНЫЕ ПОКУПКИ')
    print(f"Период с {df['order_dt'].min():%d.%m.%Y} по {df['order_dt'].max():%d.%m.%Y}")
    print('\n1. Очистка заказов')
    print(f'Заказов до очистки — {processor.initial_orders}, после — {len(df)}.')
    print(f'Исключено {removed} ({removed / processor.initial_orders:.2%}).')
    print(f'Дубликатов — {processor.duplicates_count}, '
          f'отрицательных сумм — {processor.negative_count}, '
          f'выше P99 ({processor.revenue_p99:.2f} ₽) — {processor.outliers_count}.')

    print('\n2. Аудитория до и после ограничения по числу заказов')
    print(f'Порог P95 — {processor.orders_p95:g}. Исключено профилей — '
          f'{processor.removed_users}, их заказов — {processor.removed_orders} '
          f"({processor.removed_orders / before['total_orders']:.2%}).")
    for title, metrics in [('До отбора', before), ('После отбора', after)]:
        print(f"{title} — {metrics['users_count']} пользователей, "
              f"{metrics['total_orders']} заказов, "
              f"повторных покупателей {metrics['return_rate']:.2%}, "
              f"выручка с заказа {metrics['avg_revenue']:.2f} ₽.")
    print(f"Медиана числа заказов — {after['median_orders']:g}. "
          f"Медиана средних интервалов между покупками — "
          f"{after['median_time_between_orders']:.1f} дня.")

    print('\n3. Доля покупателей с двумя и более заказами после отбора')
    events = processor.calculate_retention('first_order_event_type')
    devices = processor.calculate_retention('first_order_device')
    regions = processor.calculate_retention('first_order_region')
    print_segment('Тип первого мероприятия', events)
    print_segment('Устройство первой покупки', devices)
    print_segment('Десять крупнейших регионов по числу пользователей', regions.head(10))

    print('\n4. Сравнение долей возврата')
    if {'спорт', 'концерты'}.issubset(events.index):
        print_hypothesis('Спорт минус концерты', processor.check_event_hypothesis())
    else:
        print('Для сравнения нужны оба сегмента — спорт и концерты.')
    if len(regions) > 10:
        result = processor.check_region_hypothesis()
        print(f"Топ-10 регионов — {result['top_regions_return_rate']:.2%}, "
              f"остальные — {result['other_regions_return_rate']:.2%}.")
        print_hypothesis('Топ-10 минус остальные', result)
    else:
        print('Для сравнения с топ-10 нужно больше десяти регионов.')

    print('\n5. Выручка и день первой покупки')
    revenue = processor.analyze_revenue()
    for group, row in revenue.iterrows():
        print(f"{group} — медиана средней выручки с заказа "
              f"{row['median_revenue']:.2f} ₽.")
    rates = processor.analyze_weekday()['return_rate']
    print(f'Максимум возврата — {rates.idxmax()} ({rates.max():.2%}), '
          f'минимум — {rates.idxmin()} ({rates.min():.2%}).')

    print('\n6. Связь признаков с покупательской активностью (φK)')
    correlation = processor.calculate_correlation()
    for column, title in [('orders_count', 'Число заказов'),
                          ('orders_segment', 'Сегмент активности')]:
        print(title)
        for feature, value in correlation[column].dropna().nlargest(3).items():
            print(f'  {feature} — {value:.3f}')

    print('\n7. Рекомендации')
    print(f"Начать тест персональных подборок с сегмента {devices.index[0]} "
          f"({devices.iloc[0]['ratio_users_count']:.2%} первых покупок).")
    print('Сравнить долю вторых покупок за 30 дней с контрольной группой. '
          'Дать каждому участнику полные 30 дней наблюдения.')
    print('Отдельно изучить наиболее активные профили и их вклад в выручку.')


if __name__ == '__main__':
    main()
