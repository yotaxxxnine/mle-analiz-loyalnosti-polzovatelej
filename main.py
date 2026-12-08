from src.processing import DataProcessor


def main():
    # Создаём экземпляр класса
    processor = DataProcessor()

    # Выгружаем данные из базы данных
    processor.extract_data()

    # Загружаем данные из CSV-файлов
    processor.load_data()
    processor.load_currency_data()

    # Проверяем исходные данные
    print('=' * 60)
    print('ИСХОДНЫЕ ДАННЫЕ')
    print('=' * 60)

    print(f'Количество заказов: {len(processor.data)}')
    print(f'Количество столбцов: {processor.data.shape[1]}')
    print(f'Количество курсов валют: {len(processor.currency_data)}')

    # Выполняем предобработку
    df = processor.process_data()

    # Выводим результаты предобработки
    print('\\n' + '=' * 60)
    print('РЕЗУЛЬТАТЫ ПРЕДОБРАБОТКИ')
    print('=' * 60)

    print(f'Исходное количество заказов: {processor.initial_orders}')
    print(f'Удалено дубликатов: {processor.duplicates_count}')
    print(f'Удалено отрицательных значений: {processor.negative_count}')
    print(f'99-й перцентиль выручки: {processor.revenue_p99:.2f} ₽')
    print(f'Удалено выбросов: {processor.outliers_count}')
    print(f'Осталось заказов: {len(df)}')

    # Оцениваем общий объём удалённых данных
    removed = processor.initial_orders - len(df)

    print(f'Всего удалено заказов: {removed}')
    print(f'Доля удалённых заказов: {removed / processor.initial_orders:.2%}')

    # Проверяем типы данных
    print('\nТИПЫ ДАННЫХ')
    print(df.dtypes)

    # Проверяем пропуски
    print('\nКОЛИЧЕСТВО ПРОПУСКОВ')
    print(df.isna().sum())

    # Проверяем статистические показатели
    print('\nСТАТИСТИЧЕСКИЕ ПОКАЗАТЕЛИ')
    print(df[['revenue_rub', 'tickets_count', 'days_since_prev']].describe())

    # Проверяем количество пользователей
    print(f"\nКоличество пользователей: {df['user_id'].nunique()}")

    # Проверяем уникальность заказов
    print(f"Уникальность order_id: {df['order_id'].is_unique}")


    # Проверяем соответствие результатов тетрадке
    assert processor.initial_orders == 290611
    assert processor.duplicates_count == 40
    assert processor.negative_count == 381
    assert processor.outliers_count == 2825

    assert len(df) == 287365
    assert df['user_id'].nunique() == 21838

    assert df['revenue_rub'].isna().sum() == 0
    assert df['days_since_prev'].isna().sum() == 21838

    assert df['order_id'].is_unique

    assert round(processor.revenue_p99, 2) == 2628.42
    assert round(df['revenue_rub'].mean(), 2) == 518.73

    print('\nВсе контрольные проверки успешно пройдены!')


if __name__ == '__main__':
    main()