-- LAB ONLY. Background load while the collector runs: the same reads
-- and writes as lab/workload.sql, without the ALTER DATABASE, repeated longer.
-- run-load.sh replays this file in a loop (as sa, so the capture does not see it)
-- until the measurement ends.
SET NOCOUNT ON;
USE DemoShop;
GO
DECLARE @i int = 0, @x money;
WHILE @i < 200
BEGIN
  SELECT @x = SUM(Total) FROM dbo.Orders WHERE Status = (@i % 5) AND OrderDate > DATEADD(day, -2, sysdatetime());
  SELECT @x = SUM(Qty * Price) FROM dbo.OrderLines WHERE Sku = CONCAT('SKU', @i);
  SELECT @x = COUNT(*) FROM dbo.Customers WHERE Email LIKE CONCAT('c', @i, '@%');
  SET @i += 1;
END
UPDATE TOP (500) dbo.Orders SET CustomerID = CustomerID + 0 WHERE OrderID % 7 = 0;
GO
